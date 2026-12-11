from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from pathlib import PurePosixPath
import unicodedata

from flask import abort
from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from app.event_expense_models import EventBudgetLine, EventBudgetVersion, EventExpense, EventExpenseReceipt
from app.event_stock_models import EventInventoryLine, EventWishlist
from app.event_workflow import manila_now, money, record_event
from app.finance_models import CostCenter
from app.models import Notification, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed
from app.stock_models import PurchaseOrder
from extensions import db


PHASES = ("Preparation", "During", "After")
CATEGORIES = ("Venue", "Equipment", "Supplies", "Catering", "Transport", "Staffing",
              "Services", "Permits and fees", "Contingency", "Other")
SOURCE_TYPES = ("Manual", "Venue", "Purchase order", "Admin stock")
OPEN_BUDGET = ("Draft", "Submitted", "Returned")
EDITABLE_EXPENSE = ("Draft", "Committed", "Returned")
ACTUAL = ("Verified", "Paid")
ZERO = Decimal("0.00")
MAX_TOTAL = Decimal("1000000000000")


def expense_permissions(event, user):
    owner = event.requester_id == user.id
    finance = allowed("finance", user)
    open_event = event.status not in ("Closed", "Rejected")
    return {
        "view": owner or finance,
        "edit": (owner or finance) and open_event,
        "budget_edit": (owner or finance) and open_event and event.status != "Cancelled",
        "expense_edit": (owner or finance) and event.status in ("Approved", "Cancelled"),
        "review": finance and not owner and open_event,
        "pay": finance and not owner and open_event,
        "commit": finance and event.status == "Approved",
    }


def _require(event, user, permission):
    if not expense_permissions(event, user)[permission]:
        abort(403)


def _reviewer(event, user, record, permission="review"):
    _require(event, user, permission)
    if user.id in (record.creator_id, record.submitted_by_id):
        abort(403)


def _audit(event, user, action, description):
    record_event(event, user, action, description)


def _notify_owner(event, user, message):
    if event.requester_id != user.id:
        db.session.add(Notification(event_id=event.id, user_id=event.requester_id,
                                    message=f"{event.reference_no}: {message}"))


def _version_query(event):
    return EventBudgetVersion.query.filter_by(event_id=event.id).order_by(EventBudgetVersion.number.desc())


def _expenses(event):
    return EventExpense.query.filter_by(event_id=event.id)


def approved_budget_total(event):
    """Return the latest detailed approved amount, or None for the existing scalar workflow."""
    baseline = _version_query(event).filter_by(status="Approved").first()
    return baseline.total if baseline is not None else None


def _choose(value, choices, label):
    if value not in choices:
        raise ValueError(f"Choose a valid {label}.")
    return value


def _date(raw, label, *, optional=False):
    if optional and not raw:
        return None
    try:
        when = date.fromisoformat(raw)
        if when.year < 1900:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"Enter a valid {label}.") from None
    return when


def _quantity(raw):
    try:
        value = Decimal(raw or "1")
        if not value.is_finite() or not 0 < value < 10**9 or value != value.quantize(Decimal("0.001")):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a positive quantity with up to three decimal places.") from None
    return value


def _amount_fields(form, *, budget=False):
    quantity = _quantity(form.get("quantity"))
    rate = form.get("unit_cost")
    explicit = form.get("amount")
    if not budget and rate in (None, ""):
        if quantity != 1:
            raise ValueError("Enter a unit cost when the quantity is more than one.")
        rate = explicit
    unit_cost = money(rate, "a unit cost")
    total = (quantity * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if total >= MAX_TOTAL or (not budget and total <= 0):
        raise ValueError("Enter a valid line total within the supported amount.")
    if explicit not in ("", None) and money(explicit, "an amount") != total:
        raise ValueError("The amount must match the quantity multiplied by the unit cost.")
    return dict(quantity=quantity, unit_cost=unit_cost, amount=total)


def _cost_centers(event):
    return CostCenter.query.filter(or_(CostCenter.department_id.is_(None),
                                       CostCenter.department_id == event.department_id))


def _line_fields(event, form):
    center_raw = form.get("cost_center_id")
    center_id = positive_integer(center_raw, "cost center") if center_raw else event.cost_center_id
    if center_id is not None and not _cost_centers(event).filter(CostCenter.id == center_id).first():
        raise ValueError("The cost center must be available to the event's department.")
    return dict(
        phase=_choose(form.get("phase", "Preparation"), PHASES, "event phase"),
        category=_choose(form.get("category"), CATEGORIES, "expense category"),
        description=text_field(form.get("description"), "a description", 250),
        cost_center_id=center_id,
    )


def _new_budget(event, user, prior=None, reason=None):
    latest = _version_query(event).first()
    version = EventBudgetVersion(event_id=event.id, number=latest.number + 1 if latest else 1,
                                 status="Draft", creator_id=user.id, change_reason=reason)
    db.session.add(version)
    if prior is not None:
        columns = ("phase", "category", "description", "cost_center_id", "quantity", "unit_cost", "amount", "needed_on")
        version.lines = [EventBudgetLine(**{key: getattr(line, key) for key in columns}) for line in prior.lines]
        version.total = prior.total
    _audit(event, user, "expense_budget_drafted", f"Budget version {version.number} drafted.")
    return version


def _draft_budget(event, user):
    _require(event, user, "budget_edit")
    latest = _version_query(event).first()
    if latest is None:
        return _new_budget(event, user)
    if latest.status != "Draft":
        raise ValueError("Create a new budget version before changing lines.")
    return latest


def _budget_line(version, key):
    return EventBudgetLine.query.filter_by(version_id=version.id, id=positive_integer(key, "budget line")).first_or_404()


def _update_budget_total(version):
    total = sum((line.amount for line in version.lines), ZERO)
    if total >= MAX_TOTAL:
        raise ValueError("The combined budget is above the supported amount.")
    version.total = total


def save_budget_line(event, user, form, line_id=None):
    _require(event, user, "budget_edit")
    values = _line_fields(event, form) | _amount_fields(form, budget=True)
    values["needed_on"] = _date(form.get("needed_on"), "needed-by date", optional=True)
    version = _draft_budget(event, user)
    if line_id is None:
        if len(version.lines) >= 100:
            raise ValueError("A budget version supports up to 100 lines.")
        line = EventBudgetLine(**values)
        version.lines.append(line)
    else:
        line = _budget_line(version, line_id)
        for key, value in values.items():
            setattr(line, key, value)
    _update_budget_total(version)
    _audit(event, user, "expense_budget_line_saved", f"A line was saved in budget version {version.number}.")
    return line


def remove_budget_line(event, user, line_id):
    version = _draft_budget(event, user)
    version.lines.remove(_budget_line(version, line_id))
    _update_budget_total(version)
    _audit(event, user, "expense_budget_line_removed", f"A line was removed from budget version {version.number}.")


def budget_action(event, user, action, form):
    latest = _version_query(event).first()
    if action == "new_version":
        _require(event, user, "budget_edit")
        if latest and latest.status in ("Draft", "Submitted"):
            raise ValueError("Finish or withdraw the current budget version first.")
        reason = text_field(form.get("note"), "a reason for the budget revision", 1000, required=latest is not None)
        source = _version_query(event).filter(EventBudgetVersion.status.in_(("Approved", "Returned"))).first()
        return _new_budget(event, user, source, reason or None)
    if latest is None:
        raise ValueError("Add the budget lines first.")
    if action in ("submit", "withdraw"):
        _require(event, user, "edit" if action == "withdraw" else "budget_edit")
    elif action in ("approve", "return"):
        _reviewer(event, user, latest)
        if event.status == "Cancelled":
            raise ValueError("A cancelled event cannot approve a new budget.")
    else:
        raise ValueError("Choose a valid budget action.")
    if action == "submit" and latest.status == "Draft":
        if not latest.lines:
            raise ValueError("Add at least one budget line before submitting.")
        _update_budget_total(latest)
        latest.status = "Submitted"
        latest.submitted_by_id = user.id
        latest.submitted_at = utcnow()
        event.budget_estimate = latest.total
    elif action == "withdraw" and latest.status in OPEN_BUDGET:
        latest.status = "Withdrawn"
        note = text_field(form.get("note"), "a withdrawal reason", 1000)
        latest.review_note = note
        latest.reviewed_by_id = user.id
        latest.reviewed_at = utcnow()
        restored = approved_budget_total(event)
        if restored is not None or event.budget_approved is not None:
            event.budget_estimate = restored if restored is not None else event.budget_approved
    elif action in ("approve", "return") and latest.status == "Submitted":
        existing = finance_totals(event)
        latest.review_note = text_field(form.get("note"), "a budget review reason", 1000,
                                       required=action == "return" or latest.total < existing["actual"] + existing["committed"])
        latest.reviewed_by_id = user.id
        latest.reviewed_at = utcnow()
        latest.status = "Approved" if action == "approve" else "Returned"
        if action == "approve":
            event.budget_approved = latest.total
    else:
        raise ValueError("That action is unavailable for the current budget version.")
    _audit(event, user, "expense_budget_" + latest.status.lower(), f"Budget version {latest.number} is {latest.status.lower()}.")
    _notify_owner(event, user, f"Event budget version {latest.number} was {latest.status.lower()}.")
    return latest


def _related_orders(event):
    return PurchaseOrder.query.join(EventWishlist, EventWishlist.purchase_order_id == PurchaseOrder.id).join(
        EventInventoryLine, EventInventoryLine.id == EventWishlist.line_id,
    ).filter(EventInventoryLine.event_id == event.id)


def _source_fields(event, form, current=None):
    source = _choose(form.get("source_type", "Manual"), SOURCE_TYPES, "expense source")
    fields = dict(source_type=source, venue_id=None, purchase_order_id=None, inventory_line_id=None)
    vendor = text_field(form.get("vendor"), "a vendor", 180, required=False)
    if source == "Venue":
        if event.venue_id is None:
            raise ValueError("Choose another source because this event has no registered venue.")
        fields["venue_id"] = event.venue_id
        vendor = vendor or event.registered_venue.name
    elif source == "Purchase order":
        key = positive_integer(form.get("purchase_order_id"), "linked purchase order")
        order = _related_orders(event).filter(PurchaseOrder.id == key).first()
        if order is None or (order.status == "Cancelled" and (current is None or current.purchase_order_id != key)):
            raise ValueError("Choose a purchase order linked to this event's wishlist.")
        fields["purchase_order_id"] = order.id
        vendor = vendor or order.supplier
    elif source == "Admin stock":
        key = positive_integer(form.get("inventory_line_id"), "event stock line")
        line = EventInventoryLine.query.filter_by(id=key, event_id=event.id).first()
        if line is None or (not line.active and (current is None or current.inventory_line_id != key)):
            raise ValueError("Choose a stock line from this event.")
        fields["inventory_line_id"] = line.id
        vendor = vendor or "Admin Inventory"
    return fields | {"vendor": vendor or None}


def _expense_for(event, expense_id):
    return _expenses(event).filter_by(id=positive_integer(expense_id, "expense line")).first_or_404()


def _editable(expense):
    if expense.status not in EDITABLE_EXPENSE:
        raise ValueError("Only draft, committed, or returned expense lines can be edited.")


def save_expense(event, user, form, expense_id=None):
    _require(event, user, "expense_edit")
    expense = _expense_for(event, expense_id) if expense_id is not None else None
    if expense is not None:
        _editable(expense)
    elif _expenses(event).count() >= 250:
        raise ValueError("An event supports up to 250 expense lines.")
    values = _line_fields(event, form) | _amount_fields(form) | _source_fields(event, form, expense)
    values["incurred_on"] = _date(form.get("incurred_on"), "expense date")
    values["reference"] = text_field(form.get("reference"), "an invoice or voucher reference", 120, required=False) or None
    values["deposit_paid"] = money(form.get("deposit_paid"), "a paid deposit")
    if values["deposit_paid"] > values["amount"]:
        raise ValueError("The deposit cannot exceed the gross billed amount.")
    values["deposit_reference"] = text_field(form.get("deposit_reference"), "a deposit reference", 120,
                                             required=values["deposit_paid"] > ZERO) or None
    reason = text_field(form.get("variance_reason"), "a variance explanation", 1000, required=False)
    values["variance_reason"] = reason or (expense.variance_reason if expense else None)
    budget_key = form.get("budget_line_id")
    values["budget_line_id"] = None
    if budget_key:
        budget_id = positive_integer(budget_key, "approved budget line")
        line = EventBudgetLine.query.join(EventBudgetVersion).filter(
            EventBudgetLine.id == budget_id, EventBudgetVersion.event_id == event.id,
            EventBudgetVersion.status == "Approved",
        ).first()
        if line is None:
            raise ValueError("Choose an approved budget line from this event.")
        values["budget_line_id"] = line.id
    if expense is None:
        expense = EventExpense(event_id=event.id, creator_id=user.id, **values)
        db.session.add(expense)
        db.session.flush()
    else:
        for field, value in values.items():
            setattr(expense, field, value)
        expense.invoice_key = None
    _audit(event, user, "expense_line_saved", f"Expense #{expense.id} saved.")
    return expense


def _committed(expense):
    return expense.committed_amount if expense.status in ("Committed", "Submitted", "Returned") else ZERO


def _verify_variance(event, expense):
    other = _expenses(event).filter(EventExpense.id != expense.id).all()
    baseline = approved_budget_total(event)
    approved = (event.budget_approved or ZERO) if baseline is None else baseline
    forecast = expense.amount + sum(
        (row.amount if row.status in ACTUAL else _committed(row) for row in other), ZERO)
    if forecast > approved or (expense.committed_amount and expense.amount > expense.committed_amount):
        return True
    if expense.budget_line is not None:
        used = sum((row.amount for row in other
                    if row.budget_line_id == expense.budget_line_id and row.status in ACTUAL), ZERO)
        return used + expense.amount > expense.budget_line.amount
    return False


def _claim_invoice(event, expense):
    if not expense.reference or not expense.vendor:
        raise ValueError("Enter a vendor and invoice or internal voucher reference before submission.")
    if expense.incurred_on > manila_now().date():
        raise ValueError("Submit actual expenses on or after the expense date.")
    normalize = lambda value: "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())
    vendor, formatted_ref = normalize(expense.vendor), normalize(expense.reference)
    if not vendor or not formatted_ref:
        raise ValueError("Vendor and invoice references must contain letters or digits.")
    invoice_key = sha256(f"{vendor}\0{formatted_ref}".encode()).hexdigest()
    if _expenses(event).filter(EventExpense.invoice_key == invoice_key, EventExpense.id != expense.id).first():
        raise ValueError("An active expense already uses this vendor and invoice reference.")
    expense.invoice_key = invoice_key


def _update_actual(event):
    actual = sum((row.amount for row in _expenses(event).filter(EventExpense.status.in_(ACTUAL)).all()), ZERO)
    if actual >= MAX_TOTAL:
        raise ValueError("Verified event spending is above the supported amount.")
    event.actual_cost = actual


def expense_action(event, user, expense_id, action, form):
    expense = _expense_for(event, expense_id)
    if action == "submit":
        _require(event, user, "expense_edit")
        _editable(expense)
        _claim_invoice(event, expense)
        expense.status = "Submitted"
        expense.submitted_by_id = user.id
        expense.submitted_at = utcnow()
    elif action == "commit":
        _require(event, user, "commit")
        if expense.status not in ("Draft", "Returned") or expense.committed_amount:
            raise ValueError("Only a draft line can create a commitment.")
        latest = _version_query(event).first()
        if latest and latest.status in OPEN_BUDGET and approved_budget_total(event) is None:
            raise ValueError("Approve the detailed event budget before recording a commitment.")
        totals = finance_totals(event)
        exceeds_budget = expense.amount + totals["committed"] + totals["actual"] > totals["approved"]
        reason = text_field(form.get("note") or expense.variance_reason, "a commitment variance reason", 1000,
                            required=exceeds_budget)
        expense.variance_reason = reason or expense.variance_reason
        expense.committed_amount = expense.amount
        expense.status = "Committed"
    elif action in ("verify", "reject"):
        _reviewer(event, user, expense)
        if expense.status != "Submitted":
            raise ValueError("This expense must be submitted before Finance can review it.")
        if action == "verify":
            requires_reason = _verify_variance(event, expense)
            reason = text_field(form.get("note") or expense.variance_reason, "a variance explanation", 1000,
                                required=requires_reason)
            expense.variance_reason = reason or expense.variance_reason
            expense.status = "Verified"
            expense.review_note = text_field(form.get("note"), "a review note", 1000, required=False) or None
            _update_actual(event)
        else:
            expense.status = "Returned"
            expense.review_note = text_field(form.get("note"), "a reason for returning the expense", 1000)
        expense.reviewed_by_id = user.id
        expense.reviewed_at = utcnow()
    elif action == "pay":
        _reviewer(event, user, expense, permission="pay")
        if expense.status != "Verified":
            raise ValueError("Verify the invoice before recording its payment.")
        paid_on = _date(form.get("paid_on"), "payment date")
        if paid_on > manila_now().date():
            raise ValueError("The payment date cannot be in the future.")
        reference = form.get("payment_reference") or (expense.deposit_reference if expense.unpaid_balance == ZERO else None)
        expense.payment_reference = text_field(reference, "a payment reference", 120)
        expense.paid_on = paid_on
        expense.paid_by_id = user.id
        expense.status = "Paid"
    elif action == "void":
        _require(event, user, "expense_edit")
        if expense.status in ("Voided", "Paid") or expense.deposit_paid:
            raise ValueError("This line has recorded payments or is already voided.")
        if expense.status != "Draft":
            _reviewer(event, user, expense)
        expense.review_note = text_field(form.get("note"), "a void reason", 1000)
        had_actual = expense.status in ACTUAL
        expense.status = "Voided"
        expense.invoice_key = None
        if had_actual:
            _update_actual(event)
    else:
        raise ValueError("Choose a valid expense action.")
    _audit(event, user, "expense_line_" + expense.status.lower(), f"Expense #{expense.id} is {expense.status.lower()}.")
    _notify_owner(event, user, f"An event expense was {expense.status.lower()}.")
    return expense


def add_receipt(event, user, expense_id, *, original_filename, stored_filename, byte_size, content_type):
    _require(event, user, "expense_edit")
    expense = _expense_for(event, expense_id)
    _editable(expense)
    if len(expense.receipts) >= 10 or not 0 < byte_size <= 10 * 1024 * 1024:
        raise ValueError("An expense supports up to ten receipt files, each at most 10 MB.")
    filename = PurePosixPath(stored_filename)
    if filename.is_absolute() or ".." in filename.parts or "\\" in stored_filename or ":" in stored_filename:
        raise ValueError("Invalid receipt storage name.")
    receipt = EventExpenseReceipt(expense=expense, uploaded_by_id=user.id, byte_size=byte_size,
                                  original_filename=text_field(original_filename, "a receipt filename", 255),
                                  stored_filename=text_field(stored_filename, "a receipt storage name", 255),
                                  content_type=text_field(content_type, "a receipt media type", 120))
    db.session.add(receipt)
    _audit(event, user, "expense_receipt_added", f"A receipt was attached to expense #{expense.id}.")
    return receipt


def _summary(records, *, proposed=ZERO, approved=ZERO):
    committed = sum((_committed(row) for row in records), ZERO)
    actual = sum((row.amount for row in records if row.status in ACTUAL), ZERO)
    paid = sum((row.deposit_paid if row.status != "Paid" else row.amount
                for row in records if row.status not in ("Draft", "Voided")), ZERO)
    deposits = sum((row.deposit_paid for row in records if row.status not in ("Draft", "Voided")), ZERO)
    return {
        "proposed": proposed, "approved": approved, "committed": committed, "actual": actual,
        "paid": paid, "deposits": deposits, "variance": actual - approved, "remaining": approved - committed - actual,
    }


def finance_totals(event):
    latest = _version_query(event).filter(EventBudgetVersion.status != "Withdrawn").first()
    approved = approved_budget_total(event)
    totals = _summary(_expenses(event).all(),
                      proposed=latest.total if latest is not None else event.budget_estimate or ZERO,
                      approved=(event.budget_approved or ZERO) if approved is None else approved)
    if not _expenses(event).count() and event.status == "Closed" and event.actual_cost is not None:
        totals["actual"] = event.actual_cost
        totals["variance"] = event.actual_cost - totals["approved"]
        totals["remaining"] = totals["approved"] - event.actual_cost
    return totals


def expense_context(event, user):
    _require(event, user, "view")
    versions = _version_query(event).options(selectinload(EventBudgetVersion.lines)).all()
    latest = versions[0] if versions else None
    approved = next((version for version in versions if version.status == "Approved"), None)
    proposal = next((version for version in versions if version.status != "Withdrawn"), None)
    rows = _expenses(event).options(selectinload(EventExpense.receipts)).order_by(EventExpense.incurred_on,
                                                                                EventExpense.id).all()
    phases = {}
    for phase in PHASES:
        proposed_in_phase = sum((line.amount for line in proposal.lines if line.phase == phase), ZERO) if proposal else ZERO
        approved_in_phase = sum((line.amount for line in approved.lines if line.phase == phase), ZERO) if approved else ZERO
        phases[phase] = _summary([row for row in rows if row.phase == phase],
                                 proposed=proposed_in_phase, approved=approved_in_phase)
    return {
        "budget_versions": versions, "budget_draft": latest if latest and latest.status == "Draft" else None,
        "approved_budget": approved, "expenses": rows, "totals": finance_totals(event),
        "phase_totals": phases, "permissions": expense_permissions(event, user), "phases": PHASES,
        "categories": CATEGORIES, "source_types": SOURCE_TYPES,
        "cost_centers": _cost_centers(event).order_by(CostCenter.code).all(),
        "purchase_orders": _related_orders(event).order_by(PurchaseOrder.reference).all(),
        "inventory_lines": EventInventoryLine.query.filter_by(event_id=event.id).order_by(EventInventoryLine.id).all(),
        "today": manila_now().date(),
    }


def validate_event_finance_closeout(event):
    """Return the ledger's actual expense amount, or None for events using scalar closeout."""
    latest = _version_query(event).first()
    if latest and latest.status in OPEN_BUDGET:
        raise ValueError("Finish or withdraw the open event budget version before closing.")
    rows = _expenses(event).all()
    if any(row.status not in ("Paid", "Voided") for row in rows):
        raise ValueError("Resolve the open event expenses, commitments, and unpaid verified invoices before closing.")
    if not rows and approved_budget_total(event) is None:
        return None
    return sum((row.amount for row in rows if row.status in ACTUAL), ZERO)
