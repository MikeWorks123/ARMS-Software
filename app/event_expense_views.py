import csv
from io import BytesIO, StringIO
from pathlib import Path
from uuid import uuid4

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from app.data_ops import export_file, safe_csv_cell
from app.event_attendance_service import attendance_counts
from app.event_expense_models import EventBudgetVersion, EventExpense, EventExpenseReceipt
from app.event_expenses import (
    add_receipt, budget_action, expense_action, expense_context, expense_permissions, remove_budget_line,
    save_budget_line, save_expense, validate_event_finance_closeout,
)
from app.event_models import ManagedEvent
from app.event_stock import check_event_closeout
from app.event_workflow import decide_event, event_permissions, manila_now, visible_events
from app.services.access import allowed, require
from app.services.file_storage import validate_attachment
from app.services.listing import paginate, search
from extensions import db


event_expense = Blueprint("event_expense", __name__, url_prefix="/events")
RECEIPT_TYPES = {"pdf", "png", "jpg", "jpeg"}
BUDGET_ACTIONS = {
    "new_version": "Budget draft opened.", "submit": "Budget submitted for review.",
    "approve": "Budget approved.", "return": "Budget returned for correction.", "withdraw": "Budget draft withdrawn.",
}
EXPENSE_ACTIONS = {
    "commit": "Expense committed.", "submit": "Expense submitted for verification.",
    "verify": "Expense verified.", "reject": "Expense returned for correction.", "pay": "Payment recorded.",
    "void": "Expense voided.",
}


def can_view_finance(event, user):
    return expense_permissions(event, user)["view"]


def finance_work():
    budgets = EventBudgetVersion.query.filter(
        EventBudgetVersion.event_id == ManagedEvent.id,
        EventBudgetVersion.status.in_(("Submitted", "Returned", "Approved")),
    ).exists()
    expenses = EventExpense.query.filter(
        EventExpense.event_id == ManagedEvent.id,
        EventExpense.status.in_(("Committed", "Submitted", "Returned", "Verified", "Paid")),
    ).exists()
    return or_(budgets, expenses)


def finance_event(event_id, *, lock=False):
    visible = visible_events(current_user).with_entities(ManagedEvent.id).statement
    query = ManagedEvent.query.filter(ManagedEvent.id == event_id)
    access = ManagedEvent.id.in_(visible)
    if allowed("finance") and not allowed("admin"):
        access = or_(access, finance_work())
    if lock:
        query = query.with_for_update(of=ManagedEvent).populate_existing()
    event = query.filter(access).first_or_404()
    if not can_view_finance(event, current_user):
        abort(403)
    return event


def expense_redirect(event_id, section, page="index"):
    return redirect(url_for(f"event_expense.{page}", event_id=event_id, _anchor=section), code=303)


def finance_mutation(event_id, operation, success, section):
    try:
        operation()
        db.session.commit()
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    except IntegrityError:
        db.session.rollback()
        flash("The record changed. Reload the event and try again.", "error")
    else:
        flash(success, "success")
    return expense_redirect(event_id, section)


def finance_page(event):
    return {
        "event": event, "finance": expense_context(event, current_user),
        "attendance": attendance_counts(event.id), "today": manila_now().date(),
        "can_manage": allowed("admin"),
        "can_open_event": visible_events(current_user).filter_by(id=event.id).first() is not None,
    }


@event_expense.get("/finance")
@login_required
def queue():
    require("finance")
    records = search(ManagedEvent.query.filter(finance_work()), ManagedEvent.reference_no, ManagedEvent.name, key="q")
    page = paginate(records.order_by(ManagedEvent.starts_at.desc(), ManagedEvent.id.desc()))
    return render_template("event_expense_queue.html", page=page, can_manage=allowed("admin"))


@event_expense.get("/<int:event_id>/budget-expenses")
@login_required
def index(event_id):
    return render_template("event_expenses.html", **finance_page(finance_event(event_id)))


@event_expense.post("/<int:event_id>/budget-expenses/budget/<action>")
@login_required
def change_budget(event_id, action):
    if action not in BUDGET_ACTIONS:
        abort(404)
    event = finance_event(event_id, lock=True)
    return finance_mutation(event_id, lambda: budget_action(event, current_user, action, request.form),
                            BUDGET_ACTIONS[action], "event-budget-versions")


@event_expense.post("/<int:event_id>/budget-expenses/lines", defaults={"line_id": None})
@event_expense.post("/<int:event_id>/budget-expenses/lines/<int:line_id>")
@login_required
def budget_line(event_id, line_id):
    event = finance_event(event_id, lock=True)
    return finance_mutation(event_id, lambda: save_budget_line(event, current_user, request.form, line_id=line_id),
                            "Budget line saved.", "event-budget-versions")


@event_expense.post("/<int:event_id>/budget-expenses/lines/<int:line_id>/remove")
@login_required
def remove_line(event_id, line_id):
    event = finance_event(event_id, lock=True)
    return finance_mutation(event_id, lambda: remove_budget_line(event, current_user, line_id),
                            "Budget line removed.", "event-budget-versions")


@event_expense.post("/<int:event_id>/budget-expenses/ledger", defaults={"expense_id": None})
@event_expense.post("/<int:event_id>/budget-expenses/ledger/<int:expense_id>")
@login_required
def ledger_entry(event_id, expense_id):
    event = finance_event(event_id, lock=True)
    section = f"event-expense-{expense_id}" if expense_id else "event-expense-ledger"
    return finance_mutation(event_id, lambda: save_expense(event, current_user, request.form, expense_id=expense_id),
                            "Expense saved.", section)


@event_expense.post("/<int:event_id>/budget-expenses/ledger/<int:expense_id>/<action>")
@login_required
def change_expense(event_id, expense_id, action):
    if action not in EXPENSE_ACTIONS:
        abort(404)
    event = finance_event(event_id, lock=True)
    return finance_mutation(event_id, lambda: expense_action(event, current_user, expense_id, action, request.form),
                            EXPENSE_ACTIONS[action], f"event-expense-{expense_id}")


@event_expense.post("/<int:event_id>/budget-expenses/ledger/<int:expense_id>/receipts")
@login_required
def upload_receipt(event_id, expense_id):
    event = finance_event(event_id, lock=True)
    expense = EventExpense.query.filter_by(event_id=event.id, id=expense_id).first_or_404()
    if not expense_permissions(event, current_user)["expense_edit"]:
        abort(403)
    section = f"event-expense-{expense.id}"
    path = None
    saved = False
    try:
        file = request.files.get("file")
        if not file or not file.filename:
            raise ValueError("Choose a PDF, PNG, or JPEG receipt.")
        original = secure_filename(file.filename)
        extension = Path(original).suffix.lower().removeprefix(".")
        if extension not in RECEIPT_TYPES or len(original) > 255:
            raise ValueError("Choose a PDF, PNG, or JPEG receipt with a short filename.")
        validate_attachment(file, extension)
        folder = Path(current_app.config["UPLOAD_FOLDER"])
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"event-receipt-{uuid4().hex}.{extension}"
        path = folder / filename
        with path.open("xb") as target:
            saved = True
            file.save(target)
        add_receipt(event, current_user, expense.id, original_filename=original,
                    stored_filename=filename, byte_size=path.stat().st_size, content_type="application/octet-stream")
        db.session.commit()
    except (ValueError, IntegrityError) as error:
        db.session.rollback()
        if saved:
            path.unlink(missing_ok=True)
        flash(str(error) if isinstance(error, ValueError) else "Could not save the receipt. Try again.", "error")
    except Exception:
        db.session.rollback()
        if saved:
            path.unlink(missing_ok=True)
        raise
    else:
        flash("Receipt added.", "success")
    return expense_redirect(event_id, section)


@event_expense.get("/<int:event_id>/budget-expenses/receipts/<int:receipt_id>")
@login_required
def download_receipt(event_id, receipt_id):
    event = finance_event(event_id)
    receipt = EventExpenseReceipt.query.join(
        EventExpense, EventExpenseReceipt.expense_id == EventExpense.id,
    ).filter(EventExpenseReceipt.id == receipt_id, EventExpense.event_id == event.id).first_or_404()
    response = send_from_directory(
        current_app.config["UPLOAD_FOLDER"], receipt.stored_filename, download_name=receipt.original_filename,
        as_attachment=True, mimetype="application/octet-stream",
    )
    response.cache_control.private = True
    response.cache_control.no_store = True
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def closeout_checks(event, attendance):
    blockers = []
    if event.status == "Closed":
        return blockers
    if event.status != "Approved":
        blockers.append("The event must be approved before it can be closed.")
    if event.venue_pending:
        blockers.append("Confirm the venue booking and quantities.")
    if attendance["configured"] and not attendance["finalized"]:
        blockers.append("Finalize attendance.")
    for check in (check_event_closeout, validate_event_finance_closeout):
        try:
            check(event)
        except ValueError as error:
            blockers.append(str(error))
    return blockers


@event_expense.route("/<int:event_id>/closeout", methods=["GET", "POST"])
@login_required
def closeout(event_id):
    event = finance_event(event_id, lock=request.method == "POST")
    if request.method == "POST":
        if not event_permissions(event, current_user)["close"]:
            abort(403)
        try:
            decide_event(event, current_user, "close", request.form)
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
        else:
            flash("Event closed.", "success")
        return redirect(url_for("event_expense.closeout", event_id=event_id), code=303)
    context = finance_page(event)
    context["blockers"] = closeout_checks(event, context["attendance"])
    context["can_close"] = event_permissions(event, current_user)["close"]
    return render_template("event_expense_closeout.html", **context)


def financial_rows(event, finance, attendance):
    totals = finance["totals"]
    yield ("Event", event.reference_no, event.name)
    yield ("Event status", event.status)
    yield ("Department", event.department.name if event.department else "")
    yield ("Amounts in", "PHP")
    yield ()
    yield ("Proposed", "Approved", "Committed", "Actual", "Paid", "Deposits", "Variance", "Remaining")
    yield tuple(totals.get(key) for key in ("proposed", "approved", "committed", "actual", "paid", "deposits", "variance", "remaining"))
    yield ()
    yield ("Attendance", "Registered", "Present", "No show", "Cancelled", "Waitlisted", "Actual per attendee")
    yield ("Finalized" if attendance["finalized"] else "Provisional", attendance["registered"], attendance["present"],
           attendance["no_show"], attendance["cancelled"], attendance["waitlisted"],
           round(totals["actual"] / attendance["present"], 2) if attendance["present"] else None)
    yield ()
    yield ("Phase", "Proposed", "Approved", "Committed", "Actual", "Variance")
    for phase, values in finance["phase_totals"].items():
        yield (phase, *(values.get(key) for key in ("proposed", "approved", "committed", "actual", "variance")))
    yield ()
    yield ("Budget version", "Status", "Phase", "Category", "Description", "Quantity", "Unit cost", "Line amount", "Cost center", "Needed on")
    for version in finance["budget_versions"]:
        for line in version.lines:
            yield (version.number, version.status, line.phase, line.category, line.description,
                   line.quantity, line.unit_cost, line.amount, line.cost_center.code if line.cost_center else None, line.needed_on)
    yield ()
    yield ("Expense status", "Phase", "Category", "Description", "Amount", "Cost center",
           "Source", "Date", "Vendor", "Supplier reference", "Deposit", "Payment reference", "Receipt count")
    for expense in finance["expenses"]:
        yield (expense.status, expense.phase, expense.category, expense.description, expense.amount,
               expense.cost_center.code if expense.cost_center else None, expense.source_type, expense.incurred_on,
               expense.vendor, expense.reference, expense.deposit_paid, expense.payment_reference, len(expense.receipts))


@event_expense.get("/<int:event_id>/budget-expenses/export")
@login_required
def export(event_id):
    event = finance_event(event_id)
    finance = expense_context(event, current_user)
    output = StringIO(newline="")
    report = csv.writer(output)
    for row in financial_rows(event, finance, attendance_counts(event.id)):
        report.writerow([safe_csv_cell(value) for value in row])
    return export_file(BytesIO(output.getvalue().encode("utf-8-sig")),
                       f"{event.reference_no}-budget-expenses.csv", "text/csv")
