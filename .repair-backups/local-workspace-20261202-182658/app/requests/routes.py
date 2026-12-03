from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from requests.exceptions import RequestException
from sqlalchemy import or_

from app.integrations.power_automate import trigger_approval
from app.models import ActivityLog, ApprovalHistory, InventoryItem, ServiceRequest, Vehicle, VehicleRequest
from app.requests.validation import parse_request, vehicle_window
from app.services.vehicle_service import BOOKED_STATUSES, available_vehicles
from app.services.request_service import create_request
from extensions import db

requests_bp = Blueprint("requests_bp", __name__)


def visible_requests():
    query = ServiceRequest.query
    if current_user.role not in ("admin", "super_admin", "staff"):
        query = query.filter_by(requester_id=current_user.id)
    return query


@requests_bp.get("/")
@login_required
def dashboard():
    query = visible_requests()
    return render_template(
        "dashboard.html", requests=query.order_by(ServiceRequest.created_at.desc()).limit(10).all(),
        total=query.count(), pending=query.filter_by(status="Pending Approval").count(),
        approved=query.filter_by(status="Approved").count(), rejected=query.filter_by(status="Rejected").count(),
    )


@requests_bp.get("/list")
@login_required
def list_requests():
    query = visible_requests()
    search = request.args.get("search", "").strip()
    status = request.args.get("status", "")
    kind = request.args.get("type", "")
    if search:
        query = query.filter(or_(ServiceRequest.reference_no.ilike(f"%{search}%"),
                                 ServiceRequest.title.ilike(f"%{search}%")))
    if status:
        query = query.filter_by(status=status)
    if kind:
        query = query.filter_by(request_type=kind)
    items = query.order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc()).paginate(
        page=max(request.args.get("page", 1, type=int), 1), per_page=20, error_out=False)
    return render_template("requests.html", page=items, search=search, status=status, kind=kind)


def request_form(kind):
    items = []
    if kind == "supplies":
        items = InventoryItem.query.filter(
            InventoryItem.is_active.is_(True), InventoryItem.quantity_on_hand > InventoryItem.reserved_quantity,
        ).order_by(InventoryItem.name, InventoryItem.id).all()
    return render_template("request_form.html", request_type=kind, available_items=items)


@requests_bp.get("/vehicles/options")
@login_required
def vehicle_options():
    try:
        start, end, passengers = vehicle_window(request.args)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    options = available_vehicles(start, end, passengers).all()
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
            flash("Request saved. Automatic approvals are not configured.", "warning")
        return redirect(url_for("requests_bp.track_request", request_id=item.id))
    return request_form(request_type)


@requests_bp.get("/track/<int:request_id>")
@login_required
def track_request(request_id):
    item = db.get_or_404(ServiceRequest, request_id)
    if current_user.role not in ("admin", "super_admin", "staff") and item.requester_id != current_user.id:
        abort(403)
    history = ActivityLog.query.filter_by(request_id=item.id).order_by(ActivityLog.created_at.desc()).all()
    approvals = ApprovalHistory.query.filter_by(request_id=item.id).order_by(ApprovalHistory.stage).all()
    return render_template("track.html", item=item, history=history, approvals=approvals)


@requests_bp.get("/vehicles/availability")
@login_required
def vehicle_availability():
    vehicles = Vehicle.query.filter_by(is_active=True).order_by(Vehicle.plate_number).all()
    bookings = visible_requests().join(ServiceRequest.vehicle_details).filter(
        ServiceRequest.status.in_(BOOKED_STATUSES)
    ).order_by(VehicleRequest.departure_at).all()
    return render_template("vehicle_calendar.html", vehicles=vehicles, bookings=bookings)
