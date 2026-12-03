
import json
from datetime import datetime, date

from flask import (
    Blueprint, render_template, request,
    redirect, url_for, flash, jsonify
)
from flask_login import login_required, current_user
from sqlalchemy import or_

from extensions import db
from app.models import (
    ServiceRequest, VehicleRequest, TravelRequest,
    SuppliesRequest, SuppliesRequestItem,
    ActivityLog, Vehicle
)
from app.services.request_service import create_request
from app.services.power_automate import trigger_approval

requests_bp = Blueprint("requests_bp", __name__)


def can_view(item):
    return (
        current_user.role in ("admin", "super_admin", "staff")
        or item.requester_id == current_user.id
    )


@requests_bp.route("/")
@login_required
def dashboard():
    query = ServiceRequest.query

    if current_user.role == "requester":
        query = query.filter_by(requester_id=current_user.id)

    items = query.order_by(
        ServiceRequest.created_at.desc()
    ).limit(10).all()

    return render_template(
        "dashboard.html",
        requests=items,
        total=query.count(),
        pending=query.filter_by(status="Pending Approval").count(),
        approved=query.filter_by(status="Approved").count(),
        rejected=query.filter_by(status="Rejected").count()
    )


@requests_bp.route("/list")
@login_required
def list_requests():
    query = ServiceRequest.query

    if current_user.role == "requester":
        query = query.filter_by(requester_id=current_user.id)

    search = request.args.get("search", "").strip()
    status = request.args.get("status", "")
    request_type = request.args.get("type", "")

    if search:
        query = query.filter(or_(
            ServiceRequest.reference_no.ilike(f"%{search}%"),
            ServiceRequest.title.ilike(f"%{search}%")
        ))

    if status:
        query = query.filter_by(status=status)

    if request_type:
        query = query.filter_by(request_type=request_type)

    items = query.order_by(
        ServiceRequest.created_at.desc()
    ).paginate(page=request.args.get("page", 1, type=int),
               per_page=20, error_out=False)

    return render_template("requests.html", page=items)


@requests_bp.route("/new/<request_type>", methods=["GET", "POST"])
@login_required
def new_request(request_type):
    if request_type not in ("vehicle", "travel", "supplies"):
        return "Invalid request type", 404

    if request.method == "POST":
        try:
            data = request.form.to_dict()

            if request_type == "vehicle":
                data["request_type"] = "vehicle"
                data["passengers"] = int(data["passengers"])
                data["departure_at"] = datetime.fromisoformat(
                    data["departure_at"]
                )
                data["return_at"] = datetime.fromisoformat(
                    data["return_at"]
                )
                if data["return_at"] <= data["departure_at"]:
                    raise ValueError("Return must be after departure.")

            elif request_type == "travel":
                data["request_type"] = "travel"
                data["departure_date"] = date.fromisoformat(
                    data["departure_date"]
                )
                data["return_date"] = date.fromisoformat(
                    data["return_date"]
                )
                data["estimated_cost"] = float(
                    data.get("estimated_cost") or 0
                )
                data["accommodation"] = (
                    data.get("accommodation") == "on"
                )
                if data["return_date"] < data["departure_date"]:
                    raise ValueError("Invalid travel date range.")

            else:
                data["request_type"] = "supplies"
                data["required_date"] = date.fromisoformat(
                    data["required_date"]
                )
                data["items"] = json.loads(data.get("items_json", "[]"))

                if not data["items"]:
                    raise ValueError("Add at least one supplies item.")

                for row in data["items"]:
                    row["quantity"] = int(row["quantity"])
                    if row["quantity"] <= 0:
                        raise ValueError("Quantities must be positive.")

            item = create_request(current_user, data)

            # Workflow starts after the request is committed.
            try:
                trigger_approval(item)
            except Exception:
                item.workflow_status = "Trigger Failed"
                db.session.commit()
                flash(
                    "Request saved, but approval workflow could not start.",
                    "warning"
                )
                return redirect(url_for(
                    "requests_bp.track_request", request_id=item.id
                ))

            flash("Request submitted successfully.", "success")
            return redirect(url_for(
                "requests_bp.track_request", request_id=item.id
            ))

        except (ValueError, KeyError, TypeError) as exc:
            db.session.rollback()
            flash(str(exc), "error")

    return render_template(
        "request_form.html",
        request_type=request_type
    )


@requests_bp.route("/track/<int:request_id>")
@login_required
def track_request(request_id):
    item = db.get_or_404(ServiceRequest, request_id)

    if not can_view(item):
        return "Forbidden", 403

    history = ActivityLog.query.filter_by(
        request_id=item.id
    ).order_by(ActivityLog.created_at.desc()).all()

    from app.models import ApprovalHistory

    approvals = ApprovalHistory.query.filter_by(
        request_id=item.id
    ).order_by(ApprovalHistory.stage).all()

    return render_template(
        "track.html",
        item=item,
        history=history,
        approvals=approvals
    )


@requests_bp.route("/vehicles/availability")
@login_required
def vehicle_availability():
    vehicles = Vehicle.query.filter_by(is_active=True).all()

    bookings = ServiceRequest.query.filter_by(
        request_type="vehicle"
    ).filter(
        ServiceRequest.status.in_([
            "Pending Approval", "Approved", "In Progress"
        ])
    ).all()

    return render_template(
        "vehicle_calendar.html",
        vehicles=vehicles,
        bookings=bookings
    )
