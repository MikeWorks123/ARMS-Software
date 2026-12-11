from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.models import (
    ApprovalRule,
    Department,
    Handover,
    MaintenanceWindow,
    ReviewStep,
    ServiceRequest,
    SuppliesRequestItem,
    User,
    Vehicle,
    VehicleRequest,
)
from app.portal import amount
from app.fleet_ops import (
    fleet_maintenance_hold, record_vehicle_closeout, validate_driver_reschedule, verify_dispatch_checkout,
)
from app.review_support_models import ReviewCoverageState
from app.requests.validation import positive_integer, text_field, vehicle_window
from app.services.access import ADMIN, DUTIES, allowed, eligible_steps, require
from app.services.catalog_listing import users_listing
from app.services.events import notify, record
from app.services.listing import paginate, search
from app.services.custom_fields import filter_records, form_values, save_values
from app.services.reviews import decide, start_review
from app.services.stock_service import issue_pickup, settle_supplies
from app.services.vehicle_service import BOOKED_STATUSES, select_vehicle
from extensions import db

operations = Blueprint("operations", __name__)


def department(value):
    if not value:
        return None
    return db.get_or_404(Department, positive_integer(value, "department")).id


@operations.route("/admin/people", methods=["GET", "POST"])
@login_required
def people():
    require("admin")
    if request.method == "POST":
        try:
            form = request.form
            action = form.get("action")
            if action == "department":
                name = text_field(form.get("name"), "a department name", 120)
                db.session.add(Department(name=name))
                record("DEPARTMENT_ADDED", name)
            elif action in ("create", "access"):
                role = form.get("role")
                duty = form.get("duty") or None
                if role not in ("requester", "staff", "admin", "super_admin") or duty not in (*DUTIES, None):
                    raise ValueError("Choose a valid role and duty.")
                if role == "super_admin" and current_user.role != "super_admin":
                    abort(403)
                dep = department(form.get("department_id"))
                if duty == "manager" and not dep:
                    raise ValueError("Assign a department to this manager.")
                if action == "create":
                    name = text_field(form.get("name"), "a name", 150)
                    email = text_field(form.get("email"), "an email address", 180).lower()
                    pw = form.get("password", "")
                    if "@" not in email or len(pw) < 12:
                        raise ValueError("Enter an email address and a password of at least 12 characters.")
                    if User.query.filter(func.lower(User.email) == email).first():
                        raise ValueError("This email is already registered.")
                    target = User(name=name, email=email, is_active=True)
                    target.set_password(pw)
                    db.session.add(target)
                    previous = "New account"
                else:
                    User.query.filter(User.role.in_(ADMIN), User.is_active.is_(True)).order_by(
                        User.id
                    ).with_for_update().all()
                    target = db.get_or_404(
                        User, positive_integer(form.get("user_id"), "user"), with_for_update=True
                    )
                    if target.role == "super_admin" and current_user.role != "super_admin":
                        abort(403)
                    active = form.get("active") == "1"
                    if target.id == current_user.id and (not active or role != target.role):
                        raise ValueError("Another administrator must change your own access.")
                    if (
                        target.role in ADMIN
                        and target.is_active
                        and (not active or role not in ADMIN)
                        and User.query.filter(User.role.in_(ADMIN), User.is_active.is_(True)).count() <= 1
                    ):
                        raise ValueError("Keep at least one active administrator.")
                    previous = f"{target.role}/{target.duty}, department {target.department_id}, active {target.is_active}"
                    if target.is_active and not active:
                        target.session_version += 1
                    if not target.password_hash and not target.microsoft_oid:
                        password = form.get("initial_password", "")
                        if password and len(password) < 12:
                            raise ValueError("Use at least 12 characters for the initial password.")
                        if password:
                            target.set_password(password)
                        if active and not target.password_hash:
                            raise ValueError("Set an initial password before activating the imported account.")
                    target.is_active = active
                target.role, target.duty, target.department_id = role, duty, dep
                db.session.flush()
                changed = save_values('users', target, form_values('users', form))
                if changed:
                    record('CUSTOM_FIELDS_UPDATED', f'User #{target.id} · {len(changed)} fields.')
                reason = text_field(
                    form.get("reason") or ("Account created" if action == "create" else ""), "a reason", 300
                )
                record(
                    "USER_ACCESS",
                    f"User #{target.id}: {previous} → {role}/{duty}, department {dep}, active {target.is_active}. {reason}",
                )
            else:
                abort(400)
            db.session.commit()
            flash("Saved.", "success")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(
                "That name or email already exists." if isinstance(exc, IntegrityError) else str(exc), "error"
            )
        return redirect(url_for("operations.people"))
    return render_template(
        "people.html",
        page=paginate(users_listing()),
        duties=DUTIES,
        departments=Department.query.order_by(Department.name).all(),
    )


@operations.route("/admin/approval-rules", methods=["GET", "POST"])
@login_required
def rules():
    require("admin")
    if request.method == "POST":
        try:
            f = request.form
            if db.engine.dialect.name == "postgresql":
                db.session.execute(db.text("SELECT pg_advisory_xact_lock(76291741)"))
            if f.get("rule_id"):
                rule = db.get_or_404(
                    ApprovalRule, positive_integer(f["rule_id"], "rule"), with_for_update=True
                )
                rule.is_active = f.get("active") == "1"
            else:
                kind = f.get("type")
                duty = f.get("duty")
                if kind not in ("supplies", "vehicle", "travel") or duty not in (*DUTIES, "admin"):
                    raise ValueError("Choose a request type and approver.")
                dep = department(f.get("department_id"))
                stage = positive_integer(f.get("stage"), "stage")
                threshold = amount(f.get("minimum_cost")) if kind == "travel" else 0
                email = text_field(f.get("email"), "approver email", 180, required=False).lower()
                if (
                    email
                    and not User.query.filter(
                        func.lower(User.email) == email, User.is_active.is_(True)
                    ).first()
                ):
                    raise ValueError("Choose an active registered approver email.")
                # Reuse a disabled stage to respect existing installations' unique route constraint.
                rule = (
                    ApprovalRule.query.filter_by(request_type=kind, department_id=dep, stage=stage)
                    .with_for_update()
                    .first()
                )
                if rule and rule.is_active:
                    raise ValueError("Disable the existing stage before replacing it.")
                if not rule:
                    rule = ApprovalRule(request_type=kind, department_id=dep, stage=stage)
                    db.session.add(rule)
                rule.approver_role, rule.approver_email, rule.minimum_cost, rule.is_active = (
                    duty,
                    email or None,
                    threshold,
                    True,
                )
            db.session.flush()
            if not f.get('rule_id'):
                save_values('approval_rules', rule, form_values('approval_rules', f))
            record(
                "ROUTE_CHANGED",
                f"Rule #{rule.id} {rule.request_type}, stage {rule.stage}, approver {rule.approver_email or rule.approver_role}, minimum {rule.minimum_cost}, active {rule.is_active}",
            )
            db.session.commit()
            flash("Route saved for future submissions.", "success")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(
                "That route stage already exists." if isinstance(exc, IntegrityError) else str(exc), "error"
            )
        return redirect(url_for("operations.rules"))
    return render_template(
        "rules.html",
        rules=filter_records('approval_rules', ApprovalRule.query).order_by(ApprovalRule.request_type, ApprovalRule.stage).all(),
        departments=Department.query.order_by(Department.name).all(),
        duties=DUTIES,
    )


@operations.get("/approvals")
@login_required
def inbox():
    query = search(eligible_steps(current_user), ServiceRequest.reference_no, ServiceRequest.title)
    query = filter_records("requests", query)
    return render_template(
        "inbox.html", page=paginate(query.order_by(ReviewStep.waiting_since, ReviewStep.id))
    )


@operations.post(
    "/requests/<int:key>/action/<any(decide,cancel,reschedule,pickup,checkout,return,start):action>"
)
@login_required
def request_action(key, action):
    item = db.get_or_404(ServiceRequest, key, with_for_update=True)
    f = request.form
    try:
        if action == "decide":
            decide(
                item,
                current_user,
                positive_integer(f.get("step_id"), "stage"),
                f.get("decision"),
                text_field(f.get("comments"), "comments", 2000, required=False),
            )
        elif action == "start":
            require("admin")
            if (
                item.review_steps
                or item.status not in ("Submitted", "Pending Approval")
                or item.workflow_status not in ("Not Started", "Trigger Failed")
            ):
                raise ValueError("This request cannot enter local review.")
            start_review(item)
            record("LOCAL_REVIEW_STARTED", "Administrator routed request locally.", key)
        elif action in ("cancel", "reschedule"):
            if item.requester_id != current_user.id and not allowed("admin"):
                abort(403)
            approved_trip = bool(item.status == "Approved" and item.vehicle_details and item.review_steps)
            if not approved_trip and item.status not in ("Submitted", "Pending Approval"):
                raise ValueError("Only a pending request or an approved trip before checkout can be changed.")
            if (
                action == "reschedule"
                and not approved_trip
                and item.workflow_status not in ("Local review", "Not Started")
            ):
                raise ValueError("This trip is under external review.")
            reason = text_field(f.get("reason"), "a reason", 300)
            if action == "cancel":
                settle_supplies(item.supplies_details, False)
                item.status = "Cancelled"
                item.workflow_status = "Cancelled"
                ReviewStep.query.filter(
                    ReviewStep.request_id == key, ReviewStep.state.in_(("Waiting", "Queued"))
                ).update({"state": "Cancelled"})
                record("REQUEST_CANCELLED", reason, key)
            else:
                v = item.vehicle_details
                if not v:
                    raise ValueError("Only vehicle trips can be rescheduled.")
                start, end, count = vehicle_window(f)
                new_id = positive_integer(f.get("vehicle_id"), "vehicle")
                # Lock both vehicles in ID order to serialize swaps.
                Vehicle.query.filter(
                    Vehicle.id.in_(sorted({i for i in (v.vehicle_id, new_id) if i}))
                ).order_by(Vehicle.id).with_for_update().all()
                chosen = select_vehicle(new_id, start, end, count, exclude_request=key)
                validate_driver_reschedule(item, start, end)
                if item.cost_center_id:
                    item.budget_year = start.year
                old = f"{v.vehicle_id}, {v.departure_at}–{v.return_at}"
                v.vehicle_id, v.vehicle_type, v.departure_at, v.return_at, v.passengers = (
                    chosen.id,
                    chosen.vehicle_type,
                    start,
                    end,
                    count,
                )
                ReviewCoverageState.query.filter(
                    ReviewCoverageState.step_id.in_(db.select(ReviewStep.id).where(ReviewStep.request_id == key))
                ).delete(synchronize_session=False)
                ReviewStep.query.filter_by(request_id=key).delete(synchronize_session=False)
                start_review(item)
                record("TRIP_RESCHEDULED", f"{old} → {chosen.plate_number}, {start}–{end}. {reason}", key)
            notify(
                item.requester_id,
                key,
                f"{item.reference_no} {item.status if action == 'cancel' else 'rescheduled and submitted for review'}.",
            )
        else:
            handle_handover(item, action, f)
        db.session.commit()
        flash("Request updated.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        if action == "return":
            from app.requests.routes import track_request
            return track_request(key), 422
    return redirect(url_for("requests_bp.track_request", request_id=key))


def handle_handover(item, action, f):
    if action == "return":
        require("admin")
    else:
        require("supplies" if action == "pickup" else "fleet")
    if f.get("version", type=int) != len(item.handovers):
        raise ValueError("This handover changed. Refresh before recording another entry.")
    if action == "return":
        record_vehicle_closeout(item, f)
        return
    person = text_field(f.get("person"), "the recipient or driver", 150)
    event = Handover(request_id=item.id, actor_id=current_user.id, person=person)
    if action == "pickup":
        require("supplies")
        if not item.supplies_details or item.status not in ("Approved", "In Progress"):
            raise ValueError("Choose an approved supply request.")
        line = db.get_or_404(SuppliesRequestItem, positive_integer(f.get("line_id"), "line"))
        if line.supplies_request_id != item.supplies_details.id:
            abort(400)
        qty = positive_integer(f.get("quantity"), "pickup quantity")
        collected = sum(h.quantity for h in item.handovers if h.kind == "Pickup" and h.line_id == line.id)
        if qty > line.quantity - collected:
            raise ValueError("Pickup exceeds the remaining quantity.")
        issue_pickup(item, line, qty, collected)
        event.kind, event.line_id, event.quantity = "Pickup", line.id, qty
        prior = sum(h.quantity for h in item.handovers if h.kind == "Pickup" and h is not event)
        total = sum(row.quantity for row in item.supplies_details.items)
        item.status = "Completed" if prior + qty == total else "In Progress"
    else:
        if not item.vehicle_details or item.status != "Approved":
            raise ValueError("Trip is not ready for checkout.")
        mileage = int(f.get("mileage", ""))
        condition = text_field(f.get("condition"), "vehicle condition", 500)
        if not 0 <= mileage <= 2147483647:
            raise ValueError("Enter a valid odometer reading.")
        vehicle = Vehicle.query.filter_by(id=item.vehicle_details.vehicle_id).with_for_update().one_or_none()
        if not vehicle or not vehicle.is_active:
            raise ValueError("Vehicle is out of service or unassigned.")
        if fleet_maintenance_hold(vehicle.id):
            raise ValueError("Vehicle is under maintenance. Clear the hold or reschedule this trip.")
        occupied = (
            VehicleRequest.query.join(ServiceRequest)
            .filter(VehicleRequest.vehicle_id == vehicle.id, ServiceRequest.status == "In Progress")
            .first()
        )
        if MaintenanceWindow.query.filter(
            MaintenanceWindow.vehicle_id == vehicle.id,
            MaintenanceWindow.start <= db.func.now(),
            MaintenanceWindow.end > db.func.now(),
        ).first():
            raise ValueError("Vehicle is currently under maintenance.")
        if occupied:
            raise ValueError("This vehicle is still checked out.")
        person = verify_dispatch_checkout(item, mileage, person)
        event.person = person
        event.kind, event.mileage, event.condition = "Checkout", mileage, condition
        item.status = "In Progress"
    db.session.add(event)
    record(
        "HANDOVER_" + event.kind.upper(),
        f"{person} · {event.quantity or 0} units"
        if action == "pickup"
        else f"{person} · {event.mileage} km · {event.condition}",
        item.id,
    )
    notify(item.requester_id, item.id, f"{item.reference_no}: {event.kind} recorded for {person}.")


@operations.post("/vehicles/<int:key>/maintenance")
@login_required
def maintenance(key):
    require("fleet")
    vehicle = db.get_or_404(Vehicle, key, with_for_update=True)
    try:
        f = request.form
        if f.get("remove"):
            window = db.get_or_404(MaintenanceWindow, positive_integer(f.get("remove"), "window"))
            if window.vehicle_id != key:
                abort(400)
            record(
                "MAINTENANCE_REMOVED", f"{vehicle.plate_number}: {window.start}–{window.end}. {window.reason}"
            )
            db.session.delete(window)
        else:
            start, end, _ = vehicle_window(
                dict(departure_at=f.get("start"), return_at=f.get("end"), passengers="1")
            )
            reason = text_field(f.get("reason"), "a maintenance reason", 300)
            if (
                VehicleRequest.query.join(ServiceRequest)
                .filter(
                    VehicleRequest.vehicle_id == key,
                    ServiceRequest.status.in_(BOOKED_STATUSES),
                    VehicleRequest.departure_at < end,
                    VehicleRequest.return_at > start,
                )
                .first()
            ):
                raise ValueError("This window overlaps a booked trip.")
            if MaintenanceWindow.query.filter(
                MaintenanceWindow.vehicle_id == key,
                MaintenanceWindow.start < end,
                MaintenanceWindow.end > start,
            ).first():
                raise ValueError("Maintenance already covers this period.")
            db.session.add(MaintenanceWindow(vehicle_id=key, start=start, end=end, reason=reason))
            record("MAINTENANCE_ADDED", f"{vehicle.plate_number}: {start}–{end}. {reason}")
        db.session.commit()
        flash("Maintenance calendar updated.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("admin.vehicles"))
