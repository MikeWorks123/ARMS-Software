from datetime import date, datetime, time, timedelta, timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.event_calendar import calendar_rows, calendar_window, event_datetime
from app.event_models import EventTemplate, ManagedEvent
from app.event_stock import essential_items_pending, replace_event_lines
from app.event_stock_models import EventInventoryLine, EventWishlist
from app.event_venue import venue_form_options, venue_key
from app.event_workflow import (
    EVENT_STATUSES, create_event, decide_event, department_approvers, event_coordinators, event_for,
    event_permissions, local_time, manila_now, revise_event, update_event_task, visible_events,
)
from app.finance_models import CostCenter
from app.inventory_units import unit_choices
from app.models import Department, InventoryItem, User
from app.services.access import allowed, require
from app.services.listing import paginate, search
from app.venue_models import Venue
from extensions import db


events = Blueprint("events", __name__, url_prefix="/events")
events.add_app_template_global(event_datetime)
READINESS = (
    ("ready", "Ready"), ("items-pending", "Essential items pending"), ("override", "Ready with exception"),
    ("venue-pending", "Venue confirmation pending"),
    ("awaiting-approval", "Awaiting approval"), ("closed", "Closed"),
)
WAITING = ("Pending Department", "Pending Admin", "Revision Requested")


def missing_essentials():
    line = EventInventoryLine
    return exists().where(line.event_id == ManagedEvent.id, line.active.is_(True), line.essential.is_(True),
                          line.reserved + line.issued < line.quantity)


def pending_venue():
    return and_(ManagedEvent.venue_id.is_not(None), ManagedEvent.venue_confirmed_at.is_(None))


def readiness_label(event):
    if event.status == "Approved":
        if event.venue_pending:
            return "Venue confirmation pending"
        if essential_items_pending(event):
            return "Ready with exception" if event.override_reason else "Essential items pending"
        return "Ready"
    return "Awaiting approval" if event.status in WAITING else event.status


def manila_midnight(day):
    return datetime.combine(day, time.min, tzinfo=manila_now().tzinfo).astimezone(timezone.utc)


def date_argument(name):
    raw = request.args.get(name, "")
    if not raw:
        return None
    try:
        result = date.fromisoformat(raw)
    except ValueError:
        abort(400, description="Enter valid event filter dates.")
    if not date(2000, 1, 1) <= result < date(9999, 1, 1):
        abort(400, description="Enter valid event filter dates.")
    return result


def event_query():
    query = visible_events(current_user)
    query = search(query, ManagedEvent.reference_no, ManagedEvent.name, ManagedEvent.venue, key="q")
    for name, column in (("department", ManagedEvent.department_id), ("coordinator", ManagedEvent.assignee_id)):
        value = request.args.get(name, type=int)
        if value is not None:
            query = query.filter(column == value)
    status = request.args.get("status")
    if status in EVENT_STATUSES:
        query = query.filter(ManagedEvent.status == status)
    start, end = date_argument("from_date"), date_argument("to_date")
    if start and end and end < start:
        abort(400, description="The end date must follow the start date.")
    if start:
        query = query.filter(ManagedEvent.starts_at >= manila_midnight(start))
    if end:
        query = query.filter(ManagedEvent.starts_at < manila_midnight(end + timedelta(days=1)))
    missing = missing_essentials()
    venue_pending = pending_venue()
    readiness = {
        "ready": and_(ManagedEvent.status == "Approved", ~venue_pending, ~missing),
        "items-pending": and_(ManagedEvent.status == "Approved", ~venue_pending, missing, ManagedEvent.override_reason.is_(None)),
        "override": and_(ManagedEvent.status == "Approved", ~venue_pending, missing, ManagedEvent.override_reason.is_not(None)),
        "venue-pending": and_(ManagedEvent.status == "Approved", venue_pending),
        "awaiting-approval": ManagedEvent.status.in_(WAITING),
        "closed": ManagedEvent.status == "Closed",
    }
    selected = request.args.get("readiness")
    if selected in readiness:
        query = query.filter(readiness[selected])
    if request.args.get("attention") == "1":
        query = query.filter(or_(
            and_(ManagedEvent.status.in_(WAITING[:2]), ManagedEvent.due_at <= datetime.now(timezone.utc)),
            and_(ManagedEvent.status == "Approved", or_(missing, venue_pending)),
        ))
    return query


def choice_filters():
    scope = visible_events(current_user).with_entities(ManagedEvent.department_id, ManagedEvent.assignee_id).subquery()
    departments = Department.query.filter(Department.id.in_(select(scope.c.department_id))).order_by(Department.name).all()
    assigned = User.query.filter(User.id.in_(select(scope.c.assignee_id))).order_by(User.name).all()
    return departments, assigned


@events.get("/")
@login_required
def index():
    page = paginate(event_query().options(
        joinedload(ManagedEvent.requester), joinedload(ManagedEvent.department),
        joinedload(ManagedEvent.assignee), selectinload(ManagedEvent.inventory_lines),
    ).order_by(ManagedEvent.starts_at.desc(), ManagedEvent.id.desc()))
    departments, assigned = choice_filters()
    return render_template("event_tracker.html", page=page, departments=departments, coordinators=assigned,
                           statuses=[(status, status) for status in EVENT_STATUSES], readiness_options=READINESS,
                           readiness_labels={event.id: readiness_label(event) for event in page.items},
                           today=manila_now().date(), can_manage=allowed("admin"))


@events.get("/calendar")
@login_required
def calendar():
    today = manila_now().date()
    window = calendar_window(request.args.get("view"), request.args.get("date"), today)
    window_query = ManagedEvent.query.filter(ManagedEvent.status == "Approved",
        ManagedEvent.starts_at < window.end_at, ManagedEvent.ends_at > window.start_at,
        ManagedEvent.ends_at > manila_midnight(today))
    visible = visible_events(current_user).with_entities(ManagedEvent.id).statement
    records = window_query.filter(or_(ManagedEvent.visibility == "Company", ManagedEvent.id.in_(visible))).order_by(
        ManagedEvent.starts_at, ManagedEvent.id).all()
    detail_ids = set(db.session.scalars(select(ManagedEvent.id).where(
        ManagedEvent.id.in_([event.id for event in records]), ManagedEvent.id.in_(visible))))
    readiness_labels = {event.id: readiness_label(event) for event in records if event.id in detail_ids}
    from app.event_attendance_models import EventAttendee, EventRegistration
    from app.event_attendance_service import attendance_open_for_employees

    event_ids = [event.id for event in records]
    settings = {row.event_id: row for row in EventRegistration.query.filter(EventRegistration.event_id.in_(event_ids))}
    employee_rsvps = set(db.session.scalars(select(EventAttendee.event_id).where(
        EventAttendee.event_id.in_(event_ids), EventAttendee.user_id == current_user.id,
    )))
    registration_ids = {event.id for event in records if event.id in settings
                        and attendance_open_for_employees(event, settings[event.id])}
    return render_template("event_calendar.html", window=window, calendar=calendar_rows(records, window, today),
                           detail_event_ids=detail_ids, readiness_labels=readiness_labels, registration_ids=registration_ids,
                           employee_rsvps=employee_rsvps, today=today, can_manage=allowed("admin"))


def edit_rows(event, data):
    stock_rows, wish_rows = [], []
    if data is not None:
        for key in data.getlist("stock_key[]")[:30]:
            stock_rows.append(dict(key=key, item_id=data.get(f"stock_item_{key}"), quantity=data.get(f"stock_quantity_{key}"),
                essential=data.get(f"stock_essential_{key}") == "on", returnable=data.get(f"stock_returnable_{key}") == "on"))
        for key in data.getlist("wish_key[]")[:30]:
            wish_rows.append(dict(key=key, name=data.get(f"wish_name_{key}"), quantity=data.get(f"wish_quantity_{key}"),
                unit=data.get(f"wish_unit_{key}"), essential=data.get(f"wish_essential_{key}") == "on"))
    elif event is not None:
        venue_items = {need.inventory_id for need in event.venue_needs}
        for need in event.venue_needs:
            stock_rows.append(dict(key=f"v{need.id}", item_id=need.inventory_id, quantity=need.requested_quantity,
                                   essential=need.essential, returnable=need.reusable))
        for line in event.inventory_lines:
            if not line.active:
                continue
            if line.catalog_requested:
                if line.inventory_id in venue_items:
                    continue
                stock_rows.append(dict(key=line.id, item_id=line.inventory_id, quantity=line.quantity,
                                       essential=line.essential, returnable=line.reusable))
            else:
                wish_rows.append(dict(key=line.id, name=line.description, quantity=line.quantity, unit=line.unit,
                                      essential=line.essential))
    return stock_rows, wish_rows


def input_values(event, template, day):
    if event is None:
        return dict(name="", purpose=template.purpose if template else "", venue=(template.venue or "") if template else "",
                    starts_at=f"{day}T09:00" if day else "", ends_at=f"{day}T10:00" if day else "",
                    setup_minutes=template.setup_minutes if template else 0,
                    teardown_minutes=template.teardown_minutes if template else 0,
                    visibility="Company", template_id=template.id if template else "")
    fields = ("name", "purpose", "venue_id", "venue_space_id", "setup_minutes", "teardown_minutes", "expected_attendance",
              "visibility", "department_approver_id", "cost_center_id", "budget_estimate")
    form = {field: getattr(event, field) for field in fields}
    for field in ("starts_at", "ends_at"):
        form[field] = local_time(getattr(event, field)).strftime("%Y-%m-%dT%H:%M")
    return form


def event_form(event=None, submitted=None):
    config = EventTemplate.query.filter_by(active=True).order_by(EventTemplate.name).all()
    template = next((entry for entry in config if entry.id == request.args.get("template", type=int)), None)
    tomorrow = manila_now().date() + timedelta(days=1)
    day = date_argument("day")
    if day is not None and day < tomorrow:
        day = None
    chosen = submitted if submitted is not None else input_values(event, template, day)
    venues = Venue.query.filter_by(active=True).order_by(Venue.name).all()
    if template and submitted is None and template.venue:
        venue = next((row for row in venues if venue_key(row.name) == venue_key(template.venue)), None)
        if venue:
            chosen["venue_id"] = venue.id
    requester = event.requester if event is not None else current_user
    centers = CostCenter.query.filter(or_(CostCenter.department_id.is_(None),
        CostCenter.department_id == requester.department_id)).order_by(CostCenter.code).all()
    stock_rows, wish_rows = edit_rows(event, submitted)
    selected_ids = [row["item_id"] for row in stock_rows if str(row["item_id"]).isdigit()]
    inventory = InventoryItem.query.filter(or_(InventoryItem.is_active.is_(True),
                                          InventoryItem.id.in_(selected_ids))).order_by(InventoryItem.name).all()
    return render_template("event_form.html", form=chosen, event=event, templates=config, inventory=inventory,
                           venues=venues, venue_options=venue_form_options(venues),
                           stock_rows=stock_rows, wish_rows=wish_rows, unit_options=unit_choices(),
                           approvers=department_approvers(requester), cost_centers=centers,
                           tomorrow=tomorrow, can_manage=allowed("admin"))


@events.route("/new", methods=["GET", "POST"])
@login_required
def create():
    if request.method == "POST":
        try:
            event = create_event(current_user, request.form)
            replace_event_lines(event, request.form, user=current_user)
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
            return event_form(submitted=request.form), 400
        flash("Event submitted for department approval.", "success")
        return redirect(url_for("events.detail", event_id=event.id))
    return event_form()


@events.route("/<int:event_id>/edit", methods=["GET", "POST"])
@login_required
def edit(event_id):
    event = event_for(event_id, current_user, lock=request.method == "POST")
    if not event_permissions(event, current_user).get("edit"):
        abort(403)
    if request.method == "POST":
        try:
            revise_event(event, current_user, request.form)
            replace_event_lines(event, request.form, user=current_user)
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
            return event_form(event, request.form), 400
        flash("Event updated and sent for department review.", "success")
        return redirect(url_for("events.detail", event_id=event.id))
    return event_form(event)


@events.get("/<int:event_id>")
@login_required
def detail(event_id):
    from app.event_attendance_service import attendance_open_for_employees, employee_attendee, is_attendance_staff
    from app.event_expense_views import can_view_finance
    from app.event_expenses import approved_budget_total

    event = event_for(event_id, current_user)
    permissions = event_permissions(event, current_user)
    return render_template("event_detail.html", event=event, permissions=permissions,
                           attendance_staff=is_attendance_staff(event, current_user),
                           can_self_register=attendance_open_for_employees(event),
                           own_registration=employee_attendee(event.id, current_user.id),
                           finance_viewer=can_view_finance(event, current_user),
                           structured_budget=approved_budget_total(event) is not None,
                           readiness_label=readiness_label(event), can_manage=allowed("admin"),
                           assignees=event_coordinators() if allowed("admin") else (),
                           today=manila_now().date(), attention_flags=event_flags(event, include_finance=permissions["finance"]))


@events.post("/<int:event_id>/<action>")
@login_required
def action(event_id, action):
    event = event_for(event_id, current_user, lock=True)
    try:
        if action in ("task-add", "task-toggle"):
            if action == "task-add" and len(event.tasks) >= 50:
                raise ValueError("An event can have up to 50 checklist items.")
            update_event_task(event, current_user, request.form, action="add" if action == "task-add" else None)
        else:
            decide_event(event, current_user, action, request.form)
        db.session.commit()
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    else:
        flash("Event updated.", "success")
    return redirect(url_for("events.detail", event_id=event.id))


def event_flags(event, now=None, *, include_finance=False):
    now = now or manila_now()
    flags = []
    if event.status in WAITING[:2] and event.due_at and local_time(event.due_at) <= now:
        flags.append("Approval overdue")
    if event.status == "Approved":
        if event.venue_pending:
            flags.append("Venue confirmation pending")
        elif essential_items_pending(event):
            flags.append("Essential items pending")
        if now <= local_time(event.starts_at) <= now + timedelta(days=3):
            if any(line.active and line.reserved > 0 for line in event.inventory_lines):
                flags.append("Stock pickup due within three days")
    if event.status in ("Approved", "Cancelled") and local_time(event.ends_at) < now and any(
        line.reusable and line.issued > line.returned + line.written_off for line in event.inventory_lines
    ):
        flags.append("Reusable items overdue for return")
    if (include_finance and event.actual_cost is not None and event.budget_approved is not None
            and event.actual_cost > event.budget_approved):
        flags.append("Actual spending exceeds the approved budget")
    return flags


def event_reminders(user):
    now = manila_now()
    outstanding = exists().where(EventInventoryLine.event_id == ManagedEvent.id,
        EventInventoryLine.reusable.is_(True), EventInventoryLine.issued > EventInventoryLine.returned + EventInventoryLine.written_off)
    query = visible_events(user).filter(or_(
        and_(ManagedEvent.status.in_(WAITING[:2]), ManagedEvent.due_at <= now),
        and_(ManagedEvent.status == "Approved", or_(
            ManagedEvent.starts_at.between(now, now + timedelta(days=3)), missing_essentials(), pending_venue(),
        )),
        and_(ManagedEvent.status.in_(("Approved", "Cancelled")), ManagedEvent.ends_at < now, outstanding),
    )).options(selectinload(ManagedEvent.inventory_lines)).order_by(ManagedEvent.starts_at).limit(50)
    reminders = []
    for event in query:
        flags = event_flags(event, now)
        if flags:
            reminders.append((event, flags))
    return reminders


@events.get("/wishlist")
@login_required
def wishlist():
    require("supplies")
    view = visible_events(current_user).with_entities(ManagedEvent.id).statement
    query = EventWishlist.query.join(EventWishlist.line).join(EventInventoryLine.event).filter(
        ManagedEvent.id.in_(view), EventInventoryLine.active.is_(True))
    query = search(query, ManagedEvent.reference_no, ManagedEvent.name, EventInventoryLine.description, key="q")
    active = ("Pending Manager", "Approved", "Sourcing")
    choices = (*active, "Fulfilled", "Declined", "Cancelled", "All")
    status = request.args.get("status")
    if status in choices[:-1]:
        query = query.filter(EventWishlist.status == status)
    elif status != "All":
        query = query.filter(EventWishlist.status.in_(active))
    page = paginate(query.options(joinedload(EventWishlist.line).joinedload(EventInventoryLine.event),
                                  joinedload(EventWishlist.purchase_order)).order_by(
                                      ManagedEvent.blocking_starts_at, EventWishlist.id))
    return render_template("event_wishlist_queue.html", page=page, local_day=event_local_day,
                           statuses=[(state, state) for state in choices], can_manage=allowed("admin"))


def event_local_day(value):
    return local_time(value).date()
