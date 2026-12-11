from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.models import ServiceRequest, ServiceTarget, User, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import ADMIN, allowed, require, visible_requests
from app.services.events import notify, record
from app.services.listing import paginate, search
from app.services.custom_fields import filter_records
from extensions import db

desk = Blueprint("desk", __name__)
SERVICES = {
    "supplies": ("Office Supplies", "Request stocked office items and track pickup.", "supplies", 72),
    "vehicle": ("Company Vehicle", "Reserve an available vehicle and track your trip.", "fleet", 72),
    "travel": ("Business Travel", "Request travel approval and submit expenses after your trip.", "finance", 120),
}
ACTIVE = ("Submitted", "Pending Approval", "Approved", "In Progress")
PRIORITIES = ("Urgent", "High", "Normal", "Low")


def desk_area(kind):
    return SERVICES[kind][2]


def desk_enabled():
    return any(allowed(area) for area in ("supplies", "fleet", "finance")) or current_user.role == "staff"


def service_due(kind, created_at):
    target = db.session.get(ServiceTarget, kind)
    return created_at + timedelta(hours=target.hours if target else SERVICES[kind][3])


def staff_for(kind):
    return User.query.filter(User.is_active.is_(True), or_(
        User.role.in_((*ADMIN, "staff")), User.duty == desk_area(kind)
    )).order_by(User.name, User.id)


@desk.get("/services")
@login_required
def catalog():
    labels = {target.kind: target.hours for target in ServiceTarget.query}
    return render_template("desk_catalog.html", services=SERVICES, targets=labels)


@desk.get("/work")
@login_required
def queue():
    if not desk_enabled():
        abort(403)
    query = visible_requests(current_user)
    if request.args.get("state") == "closed":
        query = query.filter(ServiceRequest.status.in_(("Completed", "Rejected", "Cancelled")))
    else:
        query = query.filter(ServiceRequest.status.in_(ACTIVE))
    if request.args.get("kind") in SERVICES:
        query = query.filter_by(request_type=request.args["kind"])
    owner = request.args.get("owner")
    if owner == "mine":
        query = query.filter_by(assignee_id=current_user.id)
    elif owner == "unassigned":
        query = query.filter(~ServiceRequest.assignee.has(User.is_active.is_(True)))
    if request.args.get("due") == "overdue":
        query = query.filter(ServiceRequest.due_at < utcnow())
    if request.args.get("priority") in PRIORITIES:
        query = query.filter_by(priority=request.args["priority"])
    query = search(query, ServiceRequest.reference_no, ServiceRequest.title)
    urgency = db.case(*((ServiceRequest.priority == value, index) for index, value in enumerate(PRIORITIES)),
                      else_=len(PRIORITIES))
    query = filter_records('requests', query)
    page = paginate(query.order_by(urgency, ServiceRequest.due_at.asc().nulls_last(), ServiceRequest.id))
    return render_template("desk_queue.html", page=page, services=SERVICES, priorities=PRIORITIES,
                           active_states=ACTIVE)


@desk.post("/requests/<int:key>/ownership")
@login_required
def assign(key):
    item = db.get_or_404(ServiceRequest, key, with_for_update=True)
    require(desk_area(item.request_type))
    if not visible_requests(current_user).filter_by(id=key).first():
        abort(403)
    try:
        if item.status not in ACTIVE:
            raise ValueError("Only open requests can be reassigned.")
        raw = request.form.get("assignee_id")
        person = staff_for(item.request_type).filter_by(id=positive_integer(raw, "owner")).one_or_none() if raw else None
        if raw and person is None:
            raise ValueError("Choose an eligible active staff member.")
        priority = request.form.get("priority")
        if priority not in PRIORITIES:
            raise ValueError("Choose a priority.")
        reason = text_field(request.form.get("reason"), "a reason", 250)
        previous = f"{item.assignee.name if item.assignee else 'Unassigned'} · {item.priority}"
        item.assignee_id = person.id if person else None
        item.priority = priority
        if item.due_at is None:
            item.due_at = service_due(item.request_type, item.created_at)
        record("REQUEST_OWNERSHIP", f"{previous} → {person.name if person else 'Unassigned'} · {priority}. {reason}", key)
        if person:
            notify(person.id, key, f"You own {item.reference_no} ({priority.lower()} priority).")
        db.session.commit()
        flash("Request ownership saved.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("requests_bp.track_request", request_id=key))


@desk.route("/admin/service-targets", methods=["GET", "POST"])
@login_required
def targets():
    require("admin")
    if request.method == "POST":
        try:
            kind = request.form.get("kind")
            if kind not in SERVICES:
                raise ValueError("Choose a service.")
            hours = positive_integer(request.form.get("hours"), "target hours")
            if hours > 8760:
                raise ValueError("Enter between 1 and 8760 calendar hours.")
            reason = text_field(request.form.get("reason"), "a reason", 250)
            setting = db.session.get(ServiceTarget, kind, with_for_update=True)
            old = setting.hours if setting else SERVICES[kind][3]
            if setting is None:
                setting = ServiceTarget(kind=kind, hours=hours)
                db.session.add(setting)
            else:
                setting.hours = hours
            record("SERVICE_TARGET_UPDATED", f"{SERVICES[kind][0]}: {old} → {hours} hours. {reason}")
            db.session.commit()
            flash("Target saved for future requests.", "success")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        return redirect(url_for("desk.targets"))
    saved = {target.kind: target.hours for target in ServiceTarget.query}
    return render_template("desk_targets.html", services=SERVICES, saved=saved)
