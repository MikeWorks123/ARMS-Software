from datetime import timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from app.models import (
    ActivityLog,
    Department,
    DirectMessage,
    Handover,
    InventoryItem,
    Notification,
    ReviewStep,
    ServiceRequest,
    SuppliesRequestItem,
    User,
    Vehicle,
    VehicleRequest,
    utcnow,
)
from app.inventory_units import change_inventory_unit, unit_choices
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed, eligible_steps, require, visible_requests
from app.services.events import record
from app.services.listing import dates, paginate, search
from app.services.custom_fields import filter_records, form_values, save_values
from app.services.metrics import operational_metrics
from app.services.stock_service import change_stock
from app.services.vehicle_service import BOOKED_STATUSES
from extensions import db

portal = Blueprint("portal", __name__)


@portal.get("/help/user-manual")
@login_required
def user_manual():
    docs = Path(current_app.root_path).parent / "docs"
    return send_from_directory(
        docs, "RequestHub User Manual.docx", as_attachment=True, download_name="ARMS User Manual.docx",
    )


def amount(value):
    try:
        cost = Decimal(value or "0")
        if not cost.is_finite() or not 0 <= cost < 10**10 or cost != cost.quantize(Decimal(".01")):
            raise InvalidOperation
        return cost
    except InvalidOperation:
        raise ValueError("Enter a valid nonnegative amount with up to two decimal places.") from None


@portal.route("/catalog/<any(inventory,vehicles):catalog>/<int:entry_id>/edit", methods=["GET", "POST"])
@login_required
def edit_entry(catalog, entry_id):
    supply = catalog == "inventory"
    require("supplies" if supply else "fleet")
    model = InventoryItem if supply else Vehicle
    entry = db.get_or_404(model, entry_id, with_for_update=request.method == "POST")
    fields = (
        ("name", "sku", "unit", "additional_details", "reorder_level", "unit_cost", "is_active")
        if supply
        else ("vehicle_name", "plate_number", "vehicle_type", "capacity", "is_active")
    )
    before = {name: getattr(entry, name) for name in fields}
    version = sha256(repr(before).encode()).hexdigest()
    if request.method == "POST":
        try:
            form = request.form
            if form.get("version") != version:
                raise ValueError("This record changed. Review the current details and save again.")
            reason = text_field(form.get("reason"), "a reason for the change", 300)
            entry.is_active = form.get("active") == "1"
            if supply:
                entry.name = text_field(form.get("name"), "an item name", 180)
                entry.sku = text_field(form.get("sku"), "SKU", 50, required=False).upper() or None
                entry.unit = change_inventory_unit(entry, form.get("unit"))
                if "additional_details" in form:
                    entry.additional_details = text_field(
                        form.get("additional_details"), "additional details", 1000, required=False,
                    ) or None
                entry.unit_cost = amount(form.get("unit_cost"))
                entry.reorder_level = int(form.get("reorder_level", ""))
                delta = int(form.get("adjustment") or 0)
                old_stock = entry.quantity_on_hand or 0
                if not (
                    0 <= entry.reorder_level <= 2147483647
                    and entry.reserved_quantity <= old_stock + delta <= 2147483647
                ):
                    raise ValueError(
                        "Check the reorder level and stock adjustment against current reservations."
                    )
                if delta:
                    change_stock(entry, kind="Manual adjustment", reason=reason, on_hand_delta=delta)
            else:
                entry.vehicle_name = text_field(form.get("vehicle_name"), "a vehicle name", 120)
                entry.plate_number = text_field(form.get("plate_number"), "a plate number", 30).upper()
                entry.vehicle_type = text_field(form.get("vehicle_type"), "a vehicle type", 80)
                capacity = positive_integer(form.get("capacity"), "passenger seats")
                conflict = (
                    VehicleRequest.query.join(ServiceRequest)
                    .filter(
                        VehicleRequest.vehicle_id == entry.id,
                        VehicleRequest.return_at > utcnow(),
                        ServiceRequest.status.in_(BOOKED_STATUSES),
                        VehicleRequest.passengers > capacity,
                    )
                    .first()
                )
                if conflict:
                    raise ValueError("An upcoming booking needs more seats. Reschedule it first.")
                entry.capacity = capacity
            custom_changed = save_values(catalog, entry, form_values(catalog, form))
            if custom_changed:
                record('CUSTOM_FIELDS_UPDATED', f'{catalog} #{entry_id} · {len(custom_changed)} fields. {reason}')
            changes = [f"{k}: {v} → {getattr(entry, k)}" for k, v in before.items() if v != getattr(entry, k)]
            if changes:
                record("CATALOG_UPDATED", f"{catalog} #{entry.id}. " + "; ".join(changes) + ". " + reason)
            db.session.commit()
            flash("Details saved.", "success")
            return redirect(url_for("admin." + catalog))
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(
                "That SKU or plate is already registered." if isinstance(exc, IntegrityError) else str(exc),
                "error",
            )
    return render_template(
        "edit_entry.html", entry=entry, supply=supply, version=version,
        units=unit_choices(entry.unit) if supply else [],
    )


@portal.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        try:
            if request.form.get("action") == "password":
                if not current_user.check_password(request.form.get("current_password", "")):
                    raise ValueError("Current password is incorrect.")
                password = request.form.get("new_password", "")
                if len(password) < 12 or password != request.form.get("confirm"):
                    raise ValueError("Enter matching passwords of at least 12 characters.")
                current_user.set_password(password)
                current_user.session_version += 1
                record("PASSWORD_CHANGED", "User changed their local password.")
            else:
                name = text_field(request.form.get("name"), "a display name", 150)
                record("PROFILE_UPDATED", f"Display name: {current_user.name} → {name}")
                current_user.name = name
            db.session.commit()
            session["_user_id"] = current_user.get_id()
            flash("Profile saved.", "success")
            return redirect(url_for("portal.profile"))
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
    return render_template("profile.html")


@portal.route("/messages", methods=["GET", "POST"])
@login_required
def messages():
    me = current_user.id
    peer_id = request.values.get("peer", type=int)
    if request.method == "POST":
        peer = db.get_or_404(User, peer_id) if peer_id else None
        if not peer or peer.id == me or not peer.is_active:
            abort(400, description="Select an active colleague.")
        try:
            body = text_field(request.form.get("body"), "a message", 4000)
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            db.session.add(DirectMessage(sender_id=me, recipient_id=peer.id, body=body))
            db.session.commit()
        return redirect(url_for("portal.messages", peer=peer.id))
    query = DirectMessage.query.filter(or_(DirectMessage.sender_id == me, DirectMessage.recipient_id == me))
    peer = None
    if peer_id:
        peer = db.get_or_404(User, peer_id)
        query = query.filter(or_(DirectMessage.sender_id == peer_id, DirectMessage.recipient_id == peer_id))
        query.filter_by(recipient_id=me, read_at=None).update(
            {"read_at": utcnow()}, synchronize_session=False
        )
        db.session.commit()
    elif request.args.get("folder") == "unread":
        query = query.filter_by(recipient_id=me, read_at=None)
    page = paginate(search(query, DirectMessage.body).order_by(DirectMessage.id.desc()))
    people = User.query.filter(User.is_active.is_(True), User.id != me).order_by(User.name).all()
    return render_template("messages.html", page=page, people=people, peer=peer)


def filtered_requests():
    query = dates(visible_requests(current_user), ServiceRequest.created_at)
    if request.args.get("department", type=int):
        query = query.filter_by(department_id=request.args.get("department", type=int))
    for key, col in (("type", ServiceRequest.request_type), ("status", ServiceRequest.status)):
        if request.args.get(key):
            query = query.filter(col == request.args[key])
    term = request.args.get("search", "").strip()[:200]
    if term:
        query = query.filter(or_(ServiceRequest.reference_no.icontains(term, autoescape=True),
                                 ServiceRequest.title.icontains(term, autoescape=True),
                                 ServiceRequest.requester.has(User.name.icontains(term, autoescape=True))))
    if request.args.get("mine") == "1":
        query = query.filter_by(requester_id=current_user.id)
    return filter_records('requests', query)


@portal.get("/analytics")
@login_required
def analytics():
    query = filtered_requests()
    by_type = (
        query.with_entities(ServiceRequest.request_type, func.count(ServiceRequest.id))
        .group_by(ServiceRequest.request_type)
        .all()
    )
    by_status = (
        query.with_entities(ServiceRequest.status, func.count(ServiceRequest.id))
        .group_by(ServiceRequest.status)
        .all()
    )
    # EXTRACT works with both PostgreSQL and the test database.
    year = func.extract("year", ServiceRequest.created_at)
    month = func.extract("month", ServiceRequest.created_at)
    volume = (
        query.with_entities(year, month, func.count(ServiceRequest.id))
        .group_by(year, month)
        .order_by(year.desc(), month.desc())
        .limit(24)
        .all()
    )
    visible = visible_requests(current_user).with_entities(ServiceRequest.id).statement
    demand = (
        Handover.query.join(ServiceRequest)
        .join(SuppliesRequestItem, Handover.line_id == SuppliesRequestItem.id)
        .outerjoin(Department, Department.id == ServiceRequest.department_id)
        .filter(Handover.kind == "Pickup", ServiceRequest.id.in_(visible))
    )
    if request.args.get("department", type=int):
        demand = demand.filter(ServiceRequest.department_id == request.args.get("department", type=int))
    if request.args.get("type"):
        demand = demand.filter(ServiceRequest.request_type == request.args["type"])
    if request.args.get("status"):
        demand = demand.filter(ServiceRequest.status == request.args["status"])
    y = func.extract("year", Handover.occurred_at)
    m = func.extract("month", Handover.occurred_at)
    groups = (y, m, Department.name, SuppliesRequestItem.item_name, SuppliesRequestItem.unit)
    usage = (
        dates(demand, Handover.occurred_at)
        .with_entities(*groups, func.sum(Handover.quantity))
        .group_by(*groups)
        .order_by(y.desc(), m.desc(), Department.name, SuppliesRequestItem.item_name)
        .all()
    )
    selected_metric = request.args.get("metric")
    detail_page = max(1, request.args.get("detail_page", 1, type=int))
    operational, approval_target_hours = operational_metrics(query, selected_metric, detail_page)
    return render_template(
        "analytics.html",
        operational=operational,
        approval_target_hours=approval_target_hours,
        selected_metric=selected_metric,
        detail_page=detail_page,
        by_type=by_type,
        by_status=by_status,
        volume=volume,
        usage=usage,
        departments=Department.query.order_by(Department.name).all(),
        total=sum(n for _, n in by_type),
    )


@portal.get("/audit")
@login_required
def audit():
    require("admin")
    q = dates(
        search(
            ActivityLog.query.outerjoin(User, User.id == ActivityLog.user_id),
            ActivityLog.action,
            ActivityLog.details,
            User.name,
        ),
        ActivityLog.created_at,
    )
    if request.args.get("action"):
        q = q.filter(ActivityLog.action == request.args["action"])
    return render_template(
        "audit.html",
        page=paginate(q.order_by(ActivityLog.id.desc())),
        actions=db.session.query(ActivityLog.action).distinct().order_by(ActivityLog.action).all(),
    )


@portal.route("/alerts", methods=["GET", "POST"])
@login_required
def alerts():
    if request.method == "POST":
        Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
        db.session.commit()
        return redirect(url_for("portal.alerts"))
    overdue = (
        eligible_steps(current_user).filter(ReviewStep.waiting_since < utcnow() - timedelta(days=2)).all()
    )
    late = (
        visible_requests(current_user)
        .join(ServiceRequest.vehicle_details)
        .filter(ServiceRequest.status == "In Progress", VehicleRequest.return_at < utcnow())
        .order_by(VehicleRequest.return_at)
        .all()
    )
    stock = []
    if allowed("supplies"):
        stock = (
            InventoryItem.query.filter(
                InventoryItem.is_active.is_(True),
                InventoryItem.quantity_on_hand - InventoryItem.reserved_quantity
                <= InventoryItem.reorder_level,
            )
            .order_by(InventoryItem.name)
            .all()
        )
    failed = (
        ServiceRequest.query.filter_by(workflow_status="Trigger Failed").all() if allowed("admin") else []
    )
    page = paginate(Notification.query.filter_by(user_id=current_user.id).order_by(Notification.id.desc()))
    from app.event_views import event_reminders
    return render_template("alerts.html", overdue=overdue, late=late, stock=stock, failed=failed, page=page,
                           event_reminders=event_reminders(current_user))


@portal.app_context_processor
def unread_counts():
    if not current_user.is_authenticated:
        return {}
    return {
        "unread_messages": DirectMessage.query.filter_by(recipient_id=current_user.id, read_at=None).count(),
        "unread_alerts": Notification.query.filter_by(user_id=current_user.id, is_read=False).count(),
    }
