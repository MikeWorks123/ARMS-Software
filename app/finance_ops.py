from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app.finance_models import AnnualBudget, CostCenter, TravelExpense, TravelSettlement
from app.models import Department, ServiceRequest, utcnow
from app.portal import amount
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed, require, visible_requests
from app.services.events import notify, record
from app.services.finance import budget_totals
from app.services.listing import paginate
from app.services.custom_fields import filter_records, form_values, save_values
from extensions import db

finance = Blueprint("finance", __name__)
CATEGORIES = ("Transport", "Accommodation", "Meals", "Registration", "Other")


@finance.route("/finance/budgets", methods=["GET", "POST"])
@login_required
def budgets():
    require("finance")
    year = request.args.get("year", utcnow().year, type=int)
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "center":
                dep = request.form.get("department", type=int)
                if dep and not db.session.get(Department, dep):
                    raise ValueError("Choose an existing department.")
                center = CostCenter(code=text_field(request.form.get("code"), "a cost center code", 40).upper(),
                                    name=text_field(request.form.get("name"), "a cost center name", 120),
                                    department_id=dep)
                db.session.add(center)
                db.session.flush()
                save_values('cost_centers', center, form_values('cost_centers', request.form))
                record("COST_CENTER_CREATED", f"{center.code} · {center.name} · Department {dep or 'all'}")
            elif action == "limit":
                center = db.get_or_404(CostCenter, positive_integer(request.form.get("center_id"), "cost center"),
                                       with_for_update=True)
                year = positive_integer(request.form.get("year"), "budget year")
                if year > 9999:
                    raise ValueError("Choose a valid four-digit budget year.")
                limit = amount(request.form.get("limit"))
                reason = text_field(request.form.get("reason"), "a reason", 300)
                budget = AnnualBudget.query.filter_by(cost_center_id=center.id, year=year).first()
                previous = budget.limit if budget else "unset"
                if budget is None:
                    budget = AnnualBudget(cost_center_id=center.id, year=year)
                    db.session.add(budget)
                budget.limit = limit
                record("BUDGET_UPDATED", f"{center.code} {year}: {previous} → {limit}. {reason}")
            else:
                abort(400)
            db.session.commit()
            flash("Budget settings saved.", "success")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "That cost center code is already in use.", "error")
        return redirect(url_for("finance.budgets", year=year))
    centers = CostCenter.query.order_by(CostCenter.code).all()
    limits = {b.cost_center_id: b.limit for b in AnnualBudget.query.filter_by(year=year)}
    matching = filter_records('cost_centers', CostCenter.query).order_by(CostCenter.code)
    rows = [(c, limits.get(c.id), *budget_totals(c.id, year)) for c in matching]
    return render_template("finance_budgets.html", year=year, rows=rows, centers=centers,
                           departments=Department.query.order_by(Department.name).all())


@finance.get("/finance/travel")
@login_required
def travel_queue():
    require("finance")
    query = TravelSettlement.query
    if request.args.get("status"):
        query = query.filter_by(status=request.args["status"])
    query = filter_records('travel_settlements', query)
    return render_template("finance_queue.html", page=paginate(query.order_by(TravelSettlement.id.desc())))


@finance.route("/requests/<int:key>/expenses", methods=["GET", "POST"])
@login_required
def expenses(key):
    item = db.get_or_404(ServiceRequest, key, with_for_update=request.method == "POST")
    if not item.travel_details:
        abort(404)
    if not allowed("finance") and not visible_requests(current_user).filter_by(id=key).first():
        abort(403)
    settlement = item.settlement
    if request.method == "POST":
        try:
            if request.form.get("action") == "submit":
                submit_expenses(item, settlement, request.form)
            else:
                review_expenses(item, settlement, request.form)
            db.session.commit()
            flash("Travel settlement updated.", "success")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        return redirect(url_for("finance.expenses", key=key))
    return render_template("finance_expenses.html", item=item, settlement=settlement, categories=CATEGORIES,
                           today=date.today())


def submit_expenses(item, settlement, form):
    if item.requester_id != current_user.id:
        abort(403)
    if item.status not in ("Approved", "Completed") or (settlement and settlement.status != "Returned"):
        raise ValueError("This request is closed to expense submissions.")
    if item.travel_details.return_date > date.today():
        raise ValueError("Submit actual expenses after the scheduled return date.")
    fields = [form.getlist(name) for name in ("expense_date", "category", "description", "amount")]
    if not 1 <= len(fields[0]) <= 40 or len({len(values) for values in fields}) != 1:
        raise ValueError("Include between 1 and 40 expense lines.")
    rows = []
    for raw_date, category, description, raw_amount in zip(*fields):
        if not any((raw_date, description, raw_amount)):
            continue
        when = date.fromisoformat(raw_date)
        if when > date.today() or category not in CATEGORIES:
            raise ValueError("Choose a valid expense date and category.")
        rows.append(TravelExpense(expense_date=when, category=category,
                                  description=text_field(description, "an expense description", 250),
                                  amount=amount(text_field(raw_amount, "an expense amount", 30))))
    if not rows:
        raise ValueError("Add an expense line. Enter zero if the trip had no expenses.")
    if settlement is None:
        settlement = TravelSettlement(item=item, status="Submitted", total=0)
        db.session.add(settlement)
    settlement.expenses = rows
    settlement.status = "Submitted"
    settlement.total = sum(row.amount for row in rows)
    settlement.notes = text_field(form.get("notes"), "settlement notes", 1000, required=False)
    settlement.review_note = None
    record("EXPENSES_SUBMITTED", f"Actual expenses {settlement.total:.2f}.", item.id)


def review_expenses(item, settlement, form):
    require("finance")
    if current_user.id == item.requester_id:
        abort(403)
    action = form.get("action")
    if not settlement or (action, settlement.status) not in (
        ("approve", "Submitted"), ("return", "Submitted"), ("pay", "Approved for payment")
    ):
        raise ValueError("That action is unavailable for this settlement.")
    if item.cost_center_id:
        db.get_or_404(CostCenter, item.cost_center_id, with_for_update=True)
    if action == "pay":
        settlement.payment_reference = text_field(form.get("reference"), "a payment reference", 100)
        settlement.paid_by_id = current_user.id
        settlement.status = "Paid"
    else:
        variance = settlement.total > (item.travel_details.estimated_cost or 0)
        if item.cost_center_id:
            limit = AnnualBudget.query.filter_by(cost_center_id=item.cost_center_id, year=item.budget_year).first()
            if limit is not None:
                committed, actual = budget_totals(item.cost_center_id, item.budget_year, exclude=item.id)
                variance = variance or committed + actual + settlement.total > limit.limit
        settlement.review_note = text_field(form.get("review_note"), "a review reason", 1000,
                                             required=action == "return" or variance)
        settlement.reviewed_by_id = current_user.id
        settlement.status = ("Approved for payment" if settlement.total else "Settled") if action == "approve" else "Returned"
        if action == "approve":
            item.status = "Completed"
    details = f"{settlement.status} · {settlement.total:.2f}"
    if action == "pay":
        details += f" · Payment reference {settlement.payment_reference}"
    elif settlement.review_note:
        details += f" · {settlement.review_note}"
    record("EXPENSES_" + action.upper(), details, item.id)
    notify(item.requester_id, item.id, f"{item.reference_no}: travel expenses {settlement.status.lower()}.")
