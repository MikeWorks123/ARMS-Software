from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import blake2b
from uuid import uuid4

from flask import abort
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import aliased

from app.event_models import EventHistory, EventTask, EventTemplate, ManagedEvent
from app.event_stock_models import EventInventoryLine
from app.event_venue import check_event_venue, check_venue_schedule, confirm_venue, selected_venue, venue_details
from app.finance_models import CostCenter
from app.models import Notification, User, utcnow
from app.requests.validation import positive_integer, text_field
from app.review_support_models import ReviewDelegation
from app.services.access import ADMIN
from app.services.fleet_dashboard import MANILA
from extensions import db


PENDING = ("Pending Department", "Pending Admin")
EVENT_STATUSES = (*PENDING, "Revision Requested", "Approved", "Rejected", "Cancelled", "Closed")
EDITABLE = (*PENDING, "Revision Requested", "Approved")
REVIEW_HOURS = timedelta(hours=48)


def manila_now():
    return utcnow().astimezone(MANILA)


def local_time(value):
    """PostgreSQL returns aware instants; SQLite stores their UTC representation."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def department_approvers(user):
    if not user.department_id:
        return []
    return (
        User.query.filter(
            User.is_active.is_(True), User.department_id == user.department_id,
            User.duty == "manager", User.id != user.id,
        ).order_by(User.name, User.id).all()
    )


def event_coordinators():
    return (
        User.query.filter(User.is_active.is_(True), or_(User.role.in_(ADMIN), User.duty == "supplies"))
        .order_by(User.name, User.id).all()
    )


def _covers(user, primary):
    now = utcnow()
    return (
        select(ReviewDelegation.id).where(
            ReviewDelegation.primary_id == primary, ReviewDelegation.backup_id == user.id,
            ReviewDelegation.revoked_at.is_(None), ReviewDelegation.starts_at <= now,
            ReviewDelegation.ends_at > now,
        ).exists()
    )


def _department_review_access(user):
    primary = aliased(User)
    return (
        select(primary.id).where(
            primary.id == ManagedEvent.department_approver_id,
            primary.department_id == ManagedEvent.department_id,
            primary.duty == "manager", primary.is_active.is_(True),
            or_(primary.id == user.id, _covers(user, primary.id)),
        ).correlate(ManagedEvent).exists()
    )


def _department_reviewer(event, user):
    if not user.is_active or user.id == event.requester_id or user.department_id != event.department_id:
        return False
    primary = event.department_approver
    if not primary.is_active or primary.department_id != event.department_id or primary.duty != "manager":
        return False
    return user.id == primary.id or db.session.scalar(select(_covers(user, primary.id)))


def visible_events(user):
    query = ManagedEvent.query
    if user.role in ADMIN:
        return query
    access = [
        ManagedEvent.requester_id == user.id,
        ManagedEvent.assignee_id == user.id,
    ]
    if user.department_id:
        access.append(and_(ManagedEvent.department_id == user.department_id, or_(
            ManagedEvent.department_reviewed_by_id == user.id, _department_review_access(user),
        )))
    if user.duty == "supplies":
        active_inventory = select(EventInventoryLine.id).where(
            EventInventoryLine.event_id == ManagedEvent.id, EventInventoryLine.active.is_(True),
        ).correlate(ManagedEvent).exists()
        access.append(and_(ManagedEvent.status.in_(("Approved", "Cancelled", "Closed")), active_inventory))
    return query.filter(or_(*access))


def event_for(event_id, user, lock=False):
    query = visible_events(user).filter(ManagedEvent.id == event_id)
    if lock:
        query = query.with_for_update(of=ManagedEvent).populate_existing()
    return query.first_or_404()


def event_permissions(event, user):
    admin = user.role in ADMIN
    owner = user.id == event.requester_id
    assigned = user.id == event.assignee_id
    active = event.status in EDITABLE
    future = local_time(event.starts_at).date() > manila_now().date()
    can_revise = owner and (event.status in (*PENDING, "Revision Requested") or
                            (event.status == "Approved" and future))
    return {
        "review": active and (
            (event.status == "Pending Department" and _department_reviewer(event, user))
            or (event.status == "Pending Admin" and admin and not owner
                and event.department_reviewed_by_id != user.id)
        ),
        "revise": can_revise,
        "edit": can_revise,
        "cancel": (owner or admin) and active,
        "close": admin and event.status == "Approved" and not event.venue_pending and local_time(event.ends_at) <= manila_now(),
        "override": admin and event.status == "Approved" and not event.venue_pending,
        "confirm_venue": admin and event.status == "Approved" and event.venue_pending,
        "assign": admin and active,
        "stock": (admin or user.duty == "supplies") and event.status in ("Approved", "Cancelled"),
        "tasks": (admin or owner or assigned) and active,
        "finance": admin or owner or user.duty == "finance",
    }


def record_event(event, user, action, details=None):
    event.updated_at = utcnow()
    db.session.add(EventHistory(event=event, actor_id=user.id, action=action, details=details))


def _minutes(value, label):
    if value in (None, "", 0, "0"):
        return 0
    parsed = positive_integer(value, label)
    if parsed > 1440:
        raise ValueError(f"{label.capitalize()} must be between 0 and 1,440 minutes.")
    return parsed


def money(value, label):
    try:
        parsed = Decimal(value or "0")
        if not parsed.is_finite() or not 0 <= parsed < 10**12 or parsed != parsed.quantize(Decimal("0.01")):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Enter {label} with at most two decimal places.") from None
    return parsed


def _parse_local(value, label):
    try:
        if "T" not in value:
            raise ValueError
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError(f"Enter a valid local date and time for {label}.") from None
    return parsed.replace(tzinfo=MANILA)


def _event_fields(user, form):
    start = _parse_local(form.get("starts_at", ""), "event start")
    end = _parse_local(form.get("ends_at", ""), "event end")
    now = manila_now()
    if start.date() <= now.date():
        raise ValueError("Choose an event start date from tomorrow onward in Manila time.")
    if end <= start:
        raise ValueError("The event end must be after the start.")
    venue, space = selected_venue(form)
    setup_minutes = max(_minutes(form.get("setup_minutes"), "setup time"), venue.setup_minutes)
    teardown_minutes = max(_minutes(form.get("teardown_minutes"), "teardown time"), venue.teardown_minutes)
    try:
        setup = start - timedelta(minutes=setup_minutes)
        teardown = end + timedelta(minutes=teardown_minutes)
        times = [value.astimezone(timezone.utc) for value in (start, end, setup, teardown)]
    except (OverflowError, ValueError):
        raise ValueError("Choose valid event and setup dates.") from None
    if setup < now:
        raise ValueError("Setup must start in the future.")
    approvers = department_approvers(user)
    if not approvers:
        raise ValueError("No other active department approver is assigned to your department. Contact Administration.")
    selected = form.get("department_approver_id")
    if not selected and len(approvers) == 1:
        approver_id = approvers[0].id
    else:
        approver_id = positive_integer(selected, "department approver")
    if approver_id not in {approver.id for approver in approvers}:
        raise ValueError("Select an active approver from your department.")
    attendance = positive_integer(form.get("expected_attendance"), "expected attendance")
    check_venue_schedule(venue, space, times[2], times[3], attendance, setup_minutes, teardown_minutes)
    visibility = form.get("visibility", "Private")
    if visibility not in ("Company", "Private"):
        raise ValueError("Select Company or Private visibility.")
    center_id = form.get("cost_center_id")
    if center_id:
        center_id = positive_integer(center_id, "cost center")
        center = db.session.get(CostCenter, center_id)
        if not center or center.department_id not in (None, user.department_id):
            raise ValueError("Select a cost center available to your department.")
    else:
        center_id = None
    return {
        "name": text_field(form.get("name"), "event name", 180),
        "purpose": text_field(form.get("purpose"), "event purpose", 2000),
        **venue_details(venue, space),
        "starts_at": times[0], "ends_at": times[1],
        "blocking_starts_at": times[2], "blocking_ends_at": times[3],
        "setup_minutes": setup_minutes, "teardown_minutes": teardown_minutes,
        "expected_attendance": attendance,
        "department_approver_id": approver_id, "visibility": visibility, "cost_center_id": center_id,
        "budget_estimate": money(form.get("budget_estimate"), "an estimated cost"),
    }


def _advisory_lock(venue_key):
    if db.session.get_bind().dialect.name != "postgresql":
        return
    key = int.from_bytes(blake2b(venue_key.encode(), digest_size=8, person=b"RequestHubVenue").digest(),
                         "big", signed=True)
    db.session.execute(select(db.func.pg_advisory_xact_lock(key))).scalar()


def _check_venue(venue_key, starts_at, ends_at, exclude=None, *, lock=False, venue_id=None, space_id=None):
    if lock:
        _advisory_lock(venue_key)
    venue_scope = ManagedEvent.venue_key == venue_key
    if venue_id:
        registered = ManagedEvent.venue_id == venue_id
        if space_id:
            registered = and_(registered, or_(ManagedEvent.venue_space_id.is_(None), ManagedEvent.venue_space_id == space_id))
        venue_scope = or_(registered, and_(ManagedEvent.venue_id.is_(None), venue_scope))
    query = ManagedEvent.query.filter(
        venue_scope, ManagedEvent.status == "Approved",
        ManagedEvent.blocking_starts_at < ends_at, ManagedEvent.blocking_ends_at > starts_at,
    )
    if exclude is not None:
        query = query.filter(ManagedEvent.id != exclude)
    if db.session.scalar(select(query.exists())):
        raise ValueError("This venue is already reserved during the event, setup, or teardown window.")


def _approval_deadline(event):
    return min(utcnow() + REVIEW_HOURS, local_time(event.blocking_starts_at).astimezone(timezone.utc))


def _alert(user_id, event, summary, *, actor_id=None):
    if user_id is not None and user_id != actor_id:
        db.session.add(Notification(user_id=user_id, event_id=event.id,
                                    message=f"{event.reference_no} · {summary}"))


def _start_department_review(event, user, action):
    from app.event_expenses import approved_budget_total
    event.status = "Pending Department"
    event.due_at = _approval_deadline(event)
    event.department_reviewed_by_id = None
    event.budget_approved = approved_budget_total(event) if event.id is not None else None
    event.approved_at = None
    event.override_reason = None
    event.venue_confirmed_at = None
    event.venue_confirmation_note = None
    record_event(event, user, action, "Sent to the department approver.")
    db.session.flush()
    recipients = db.session.scalars(select(User.id).where(
        User.id != user.id, User.is_active.is_(True), User.department_id == event.department_id,
        or_(User.id == event.department_approver_id, _covers(User, event.department_approver_id)),
    )).all()
    for user_id in recipients:
        _alert(user_id, event, "An event request needs your department review.")


def create_event(user, form):
    values = _event_fields(user, form)
    _check_venue(values["venue_key"], values["blocking_starts_at"], values["blocking_ends_at"],
                 venue_id=values["venue_id"], space_id=values["venue_space_id"])
    template_id = form.get("template_id")
    template = db.session.get(EventTemplate, positive_integer(template_id, "template")) if template_id else None
    if template_id and (not template or not template.active):
        raise ValueError("Choose an active event template.")
    event = ManagedEvent(reference_no=f"EVT-{uuid4().hex[:12].upper()}",
                         requester_id=user.id, department_id=user.department_id, template=template, **values)
    db.session.add(event)
    _start_department_review(event, user, "submitted")
    if template:
        for title in template.task_titles:
            db.session.add(EventTask(event=event, title=title, assignee_id=user.id, due_at=event.starts_at))
    db.session.flush()
    return event


def revise_event(event, user, form):
    if not event_permissions(event, user)["revise"]:
        abort(403)
    if user.department_id != event.department_id:
        raise ValueError("Your department has changed. Create a new request from your current department.")
    from app.event_attendance_service import ensure_attendance_event_change
    values = _event_fields(user, form)
    ensure_attendance_event_change(event, values)
    _check_venue(values["venue_key"], values["blocking_starts_at"], values["blocking_ends_at"], event.id,
                 venue_id=values["venue_id"], space_id=values["venue_space_id"])
    if event.status == "Approved":
        from app.event_stock import check_event_reschedule, release_event_stock
        check_event_reschedule(event)
        release_event_stock(event)
    for field, value in values.items():
        setattr(event, field, value)
    _start_department_review(event, user, "resubmitted")
    return event


def _review(event, user, action, form):
    if local_time(event.blocking_starts_at) <= manila_now() and action == "approve":
        raise ValueError("The scheduled setup time has passed. Return this event for rescheduling.")
    note = text_field(form.get("note"), "a review note", 1000, required=action != "approve")
    if action in ("return", "reject"):
        event.status = "Revision Requested" if action == "return" else "Rejected"
        event.due_at = None
        record_event(event, user, "returned_for_revision" if action == "return" else "rejected", note)
        _alert(event.requester_id, event, "Your event was returned for revision." if action == "return" else "Your event request was rejected.")
        return
    if event.status == "Pending Department":
        event.status = "Pending Admin"
        event.department_reviewed_by_id = user.id
        event.due_at = _approval_deadline(event)
        record_event(event, user, "department_approved", note)
        _alert(event.requester_id, event, "Your event passed department review and is awaiting Admin approval.")
        eligible_admins = db.session.scalars(select(User.id).where(
            User.is_active.is_(True), User.role.in_(ADMIN), User.id.not_in((user.id, event.requester_id)),
        )).all()
        for admin_id in eligible_admins:
            _alert(admin_id, event, "An event request needs Admin Manager approval.")
        return
    check_event_venue(event)
    from app.event_expenses import approved_budget_total
    budget = form.get("budget_approved")
    baseline = approved_budget_total(event)
    if baseline is not None:
        event.budget_approved = baseline
    else:
        event.budget_approved = money(budget, "an approved cost") if budget not in ("", None) else event.budget_estimate
    event.status = "Approved"
    event.approved_at = utcnow()
    if event.venue_id is not None and event.venue_kind == "Internal" and not event.venue_needs:
        event.venue_confirmed_at = event.approved_at
    event.due_at = None
    if event.assignee_id is None:
        event.assignee_id = user.id
    record_event(event, user, "admin_approved", note)
    _alert(event.requester_id, event, "Your event is approved. Check the tracker for resource readiness.")


def decide_event(event, user, action, form):
    """Apply a workflow decision to an event locked by the caller."""
    permission_keys = {"approve": "review", "return": "review", "reject": "review",
                       "cancel": "cancel", "close": "close", "override": "override", "assign": "assign",
                       "confirm-venue": "confirm_venue"}
    if action not in permission_keys:
        raise ValueError("Unknown event action.")
    if not event_permissions(event, user)[permission_keys[action]]:
        abort(403)
    if action in ("approve", "return", "reject"):
        _review(event, user, action, form)
        return event
    if action == "confirm-venue":
        confirm_venue(event, user, form)
        return event
    if action == "assign":
        assignee_id = positive_integer(form.get("assignee_id"), "Admin coordinator")
        if assignee_id not in {person.id for person in event_coordinators()}:
            raise ValueError("Choose an active Admin or Inventory coordinator.")
        if event.assignee_id != assignee_id:
            event.assignee_id = assignee_id
            record_event(event, user, "coordinator_assigned")
            _alert(assignee_id, event, "You were assigned as the event coordinator.", actor_id=user.id)
        return event
    if action == "override":
        from app.event_stock import essential_items_pending
        if not essential_items_pending(event):
            raise ValueError("There are no essential resource shortages to override.")
        reason = text_field(form.get("note"), "a reason and contingency plan", 1000)
        event.override_reason = reason
        record_event(event, user, "readiness_overridden", reason)
        _alert(event.requester_id, event, "Admin recorded a contingency plan for the missing essential resources.")
        return event
    if action == "close":
        from app.event_attendance_service import attendance_ready_for_closeout
        from app.event_expenses import validate_event_finance_closeout
        from app.event_stock import finish_event_stock

        attendance_ready_for_closeout(event)
        verified_total = validate_event_finance_closeout(event)
        finish_event_stock(event)
        event.actual_cost = verified_total if verified_total is not None else money(
            text_field(form.get("actual_cost"), "actual cost", 28), "actual cost"
        )
        event.status = "Closed"
        note = text_field(form.get("note"), "closeout note", 1000, required=False)
        record_event(event, user, "closed", note)
        _alert(event.requester_id, event, "Your event was closed.")
        return event
    from app.event_stock import release_event_stock
    note = text_field(form.get("note"), "a cancellation reason", 1000)
    release_event_stock(event, cancel=True)
    event.status = "Cancelled"
    event.due_at = None
    record_event(event, user, "cancelled", note)
    _alert(event.requester_id, event, "Your event was cancelled.", actor_id=user.id)


def update_event_task(event, user, form, *, action=None):
    if not event_permissions(event, user)["tasks"]:
        abort(403)
    action = action or form.get("task_action")
    if action == "add":
        title = text_field(form.get("title"), "a checklist item", 160)
        raw_due = form.get("task_due_at")
        try:
            due = _parse_local(raw_due, "checklist due time").astimezone(timezone.utc) if raw_due else None
        except OverflowError:
            raise ValueError("Choose a valid checklist due date.") from None
        selected = form.get("task_assignee_id")
        assignee_id = positive_integer(selected, "checklist assignee") if selected else None
        if assignee_id not in (None, event.requester_id, event.assignee_id):
            raise ValueError("Choose the organizer or the assigned coordinator.")
        db.session.add(EventTask(event=event, title=title, assignee_id=assignee_id, due_at=due))
        record_event(event, user, "checklist_item_added", title)
        _alert(assignee_id, event, "A checklist item was assigned to you.", actor_id=user.id)
        return
    if action not in ("complete", "reopen"):
        raise ValueError("Unknown checklist action.")
    task_id = positive_integer(form.get("task_id"), "checklist item")
    task = EventTask.query.filter_by(event_id=event.id, id=task_id).first_or_404()
    if action == "complete" and not task.completed_at:
        task.completed_at = utcnow()
        record_event(event, user, "checklist_item_completed", task.title)
    if action == "reopen" and task.completed_at:
        task.completed_at = None
        record_event(event, user, "checklist_item_reopened", task.title)
