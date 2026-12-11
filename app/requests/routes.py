from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from requests.exceptions import RequestException

from app.integrations.power_automate import trigger_approval
from app.models import ActivityLog, ApprovalHistory, InventoryItem, ServiceRequest, Vehicle, VehicleRequest
from app.services.access import allowed, visible_requests as scoped_requests
from app.desk import ACTIVE, PRIORITIES, desk_area, staff_for
from app.portal import filtered_requests
from app.services.finance import cost_centers
from app.models import Department, RequestAttachment, ReviewStep
from app.requests.validation import parse_request, vehicle_window
from app.services.vehicle_service import BOOKED_STATUSES, available_vehicles
from app.services.request_service import create_request
from app.services.custom_fields import filter_records, form_values
from extensions import db

requests_bp = Blueprint("requests_bp", __name__)


def visible_requests():
    return scoped_requests(current_user)


@requests_bp.get("/")
@login_required
def dashboard():
    from app.services.dashboard import dashboard_data
    return render_template("dashboard.html", **dashboard_data(current_user, visible_requests()))


@requests_bp.get("/list")
@login_required
def list_requests():
    query = filtered_requests()
    search = request.args.get("search", "").strip()
    status = request.args.get("status", "")
    kind = request.args.get("type", "")
    order = ServiceRequest.created_at.asc() if request.args.get("order") == "oldest" else ServiceRequest.created_at.desc()
    items = query.order_by(order, ServiceRequest.id.desc()).paginate(
        page=max(request.args.get("page", 1, type=int), 1), per_page=20, error_out=False)
    return render_template("requests.html", page=items, search=search, status=status, kind=kind, departments=Department.query.order_by(Department.name).all())


def request_form(kind):
    items = []
    if kind == "supplies":
        items = InventoryItem.query.filter(
            InventoryItem.is_active.is_(True), InventoryItem.quantity_on_hand > InventoryItem.reserved_quantity,
        ).order_by(InventoryItem.name, InventoryItem.id).all()
    return render_template("request_form.html", request_type=kind, available_items=items, centers=cost_centers(current_user).all())


@requests_bp.get("/vehicles/options")
@login_required
def vehicle_options():
    try:
        start, end, passengers = vehicle_window(request.args)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    exclude=request.args.get("exclude",type=int)
    if exclude:
        existing=db.get_or_404(ServiceRequest,exclude)
        if existing.requester_id!=current_user.id and current_user.role not in ("admin","super_admin"):
            abort(403)
    options = available_vehicles(start, end, passengers,exclude).all()
    response = jsonify(vehicles=[{"id": v.id, "label": f"{v.vehicle_name or v.vehicle_type or 'Vehicle'} · {v.plate_number} · {v.capacity} seats"} for v in options])
    response.cache_control.no_store = True
    return response


@requests_bp.route("/new/<request_type>", methods=["GET", "POST"])
@login_required
def new_request(request_type):
    if request_type not in ("vehicle", "travel", "supplies"):
        abort(404)
    if request.method == "POST":
        try:
            data = parse_request(request_type, request.form)
            data['custom_values'] = form_values('requests', request.form)
            item = create_request(current_user, data)
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return request_form(request_type), 400

        if current_app.config.get("POWER_AUTOMATE_URL"):
            try:
                trigger_approval(item)
            except (RequestException, ValueError) as exc:
                current_app.logger.warning("Approval dispatch for request %s failed (%s).", item.id, type(exc).__name__)
                flash("Request saved. Approval delivery needs administrator review.", "warning")
            else:
                flash("Request submitted for approval.", "success")
        else:
            flash("Request submitted for local approval.", "success")
        return redirect(url_for("requests_bp.track_request", request_id=item.id))
    return request_form(request_type)


@requests_bp.get("/track/<int:request_id>")
@login_required
def track_request(request_id):
    item = db.get_or_404(ServiceRequest, request_id)
    if not visible_requests().filter_by(id=item.id).first():
        abort(403)
    history = ActivityLog.query.filter_by(request_id=item.id).order_by(ActivityLog.created_at.desc()).all()
    approvals = ApprovalHistory.query.filter_by(request_id=item.id).order_by(ApprovalHistory.stage).all()
    from app.services.access import eligible_steps
    return render_template("track.html", item=item, history=history, approvals=approvals,
                           desk_states=ACTIVE, desk_priorities=PRIORITIES,
                           desk_staff=staff_for(item.request_type).all() if allowed(desk_area(item.request_type)) else None,
                           attachments=RequestAttachment.query.filter_by(request_id=item.id).order_by(RequestAttachment.id).all(),
                           my_step=eligible_steps(current_user).filter(ReviewStep.request_id==item.id).first())


@requests_bp.get("/vehicles/availability")
@login_required
def vehicle_availability():
    vehicles = Vehicle.query.filter_by(is_active=True)
    if allowed('fleet'):
        vehicles = filter_records('vehicles', vehicles)
    vehicles = vehicles.order_by(Vehicle.plate_number).all()
    bookings = filter_records('requests', visible_requests().join(ServiceRequest.vehicle_details)).filter(
        ServiceRequest.status.in_(BOOKED_STATUSES)
    ).order_by(VehicleRequest.departure_at).all()
    return render_template("vehicle_calendar.html", vehicles=vehicles, bookings=bookings)
