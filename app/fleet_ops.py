from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.fleet_models import DriverDispatch, FleetDriver, FleetIncident, FleetServiceRecord
from app.models import Handover, ServiceRequest, Vehicle, VehicleRequest, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import require
from app.services.events import notify, record
from app.services.listing import paginate
from app.services.vehicle_service import BOOKED_STATUSES, select_vehicle
from extensions import db

fleet = Blueprint("fleet", __name__)

SERVICE_CATEGORIES = ("Oil and filters", "Tires", "Brakes", "Inspection", "Registration", "Other")
INCIDENT_CATEGORIES = ("Damage", "Breakdown", "Collision", "Safety concern", "Other")


def driver_conflicts(request_id, start, end):
    return (
        DriverDispatch.query.join(VehicleRequest, VehicleRequest.request_id == DriverDispatch.request_id)
        .join(ServiceRequest, ServiceRequest.id == DriverDispatch.request_id)
        .filter(
            DriverDispatch.request_id != request_id,
            ServiceRequest.status.in_(BOOKED_STATUSES),
            VehicleRequest.departure_at < end,
            or_(
                VehicleRequest.return_at > start,
                (ServiceRequest.status == "In Progress") & (VehicleRequest.return_at < func.now()),
            ),
        )
    )


def available_drivers(item):
    """The route enforces availability again after acquiring the selected driver lock."""
    trip = item.vehicle_details
    conflicts = driver_conflicts(item.id, trip.departure_at, trip.return_at)
    assigned = conflicts.with_entities(DriverDispatch.driver_id).statement
    return (
        FleetDriver.query.filter(FleetDriver.is_active.is_(True), ~FleetDriver.id.in_(assigned))
        .order_by(FleetDriver.name, FleetDriver.employee_no)
        .all()
    )


def locked_driver(driver_id):
    driver = db.session.get(FleetDriver, driver_id, with_for_update=True, populate_existing=True)
    if not driver or not driver.is_active:
        raise ValueError("Choose an active driver.")
    return driver


def validate_driver_slot(driver_id, item, start, end):
    driver = locked_driver(driver_id)
    if driver_conflicts(item.id, start, end).filter(DriverDispatch.driver_id == driver_id).first():
        raise ValueError("The assigned driver already has a trip in that time window.")
    return driver


def validate_driver_reschedule(item, start, end):
    if not item.driver_dispatch:
        return
    try:
        validate_driver_slot(item.driver_dispatch.driver_id, item, start, end)
    except ValueError as exc:
        raise ValueError("The driver cannot cover these times. Choose another window or ask fleet to reassign the driver.") from exc


def current_mileage(vehicle_id):
    handover_reading = db.session.scalar(
        select(func.max(Handover.mileage))
        .join(VehicleRequest, VehicleRequest.request_id == Handover.request_id)
        .where(VehicleRequest.vehicle_id == vehicle_id)
    )
    service_reading = db.session.scalar(
        select(func.max(FleetServiceRecord.odometer)).where(FleetServiceRecord.vehicle_id == vehicle_id)
    )
    readings = [value for value in (handover_reading, service_reading) if value is not None]
    return max(readings, default=None)


def verify_dispatch_handover(item, action, mileage, person):
    trip = item.vehicle_details
    if action == "checkout":
        # The existing checkout path already holds a vehicle lock.
        prior_mileage = current_mileage(trip.vehicle_id)
        if prior_mileage is not None and mileage < prior_mileage:
            raise ValueError(f"Checkout mileage cannot be below the last recorded {prior_mileage:,} km.")
    dispatch = item.driver_dispatch
    if not dispatch:
        if action == "checkout" and trip.driver_required:
            raise ValueError("Assign an available driver before recording checkout.")
        return text_field(person, "the driver", 150)
    if action == "return":
        checkout = next((entry for entry in item.handovers if entry.kind == "Checkout"), None)
        return checkout.person if checkout else dispatch.driver.name
    driver = validate_driver_slot(dispatch.driver_id, item, trip.departure_at, trip.return_at)
    checked_out = (
        DriverDispatch.query.join(ServiceRequest, ServiceRequest.id == DriverDispatch.request_id)
        .filter(DriverDispatch.driver_id == driver.id, DriverDispatch.request_id != item.id,
                ServiceRequest.status == "In Progress")
        .first()
    )
    if checked_out:
        raise ValueError("This driver has another trip checked out.")
    return driver.name


def parse_date(value, label, optional=False):
    if optional and not value:
        return None
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        raise ValueError(f"Enter a valid {label}.") from None


def parse_mileage(value):
    if value == "0":
        return 0
    return positive_integer(value, "mileage")


def service_due(records, mileage):
    latest_by_category = {}
    for entry in records:
        latest_by_category.setdefault(entry.category, entry)
    today = date.today()
    return [
        entry for entry in latest_by_category.values()
        if (entry.next_date and entry.next_date <= today)
        or (entry.next_odometer is not None and mileage is not None and entry.next_odometer <= mileage)
    ]


@fleet.get("/fleet")
@login_required
def overview():
    require("fleet")
    query = ServiceRequest.query.join(ServiceRequest.vehicle_details).filter(
        ServiceRequest.status.in_(BOOKED_STATUSES),
        or_(VehicleRequest.return_at >= func.now(), ServiceRequest.status == "In Progress"),
    )
    if request.args.get("dispatch") == "unassigned":
        query = query.filter(VehicleRequest.driver_required.is_(True), ~ServiceRequest.driver_dispatch.has())
    trips = paginate(query.order_by(VehicleRequest.departure_at, ServiceRequest.id))
    drivers = FleetDriver.query.order_by(FleetDriver.name, FleetDriver.employee_no).all()
    vehicles = Vehicle.query.order_by(Vehicle.plate_number).all()
    records = FleetServiceRecord.query.order_by(FleetServiceRecord.service_date.desc(), FleetServiceRecord.id.desc()).all()
    records_by_vehicle = {}
    for entry in records:
        records_by_vehicle.setdefault(entry.vehicle_id, []).append(entry)
    due = [
        (vehicle, entry)
        for vehicle in vehicles if vehicle.id in records_by_vehicle
        for entry in service_due(records_by_vehicle[vehicle.id], current_mileage(vehicle.id))
    ]
    return render_template("fleet_overview.html", drivers=drivers, trips=trips, vehicles=vehicles, due=due)


@fleet.post("/fleet/drivers")
@login_required
def add_driver():
    require("fleet")
    try:
        name = text_field(request.form.get("name"), "the driver's name", 150)
        employee_no = text_field(request.form.get("employee_no", "").upper(), "an employee number", 50)
        db.session.add(FleetDriver(name=name, employee_no=employee_no))
        record("FLEET_DRIVER_ADDED", f"{name} ({employee_no})")
        db.session.commit()
        flash("Driver added.", "success")
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        flash("This employee number is already in the driver roster." if isinstance(exc, IntegrityError) else str(exc), "error")
    return redirect(url_for("fleet.overview"))


@fleet.post("/fleet/drivers/<int:key>/availability")
@login_required
def driver_availability(key):
    require("fleet")
    driver = db.get_or_404(FleetDriver, key, with_for_update=True)
    active = request.form.get("active")
    if active not in ("0", "1"):
        abort(400)
    try:
        reason = text_field(request.form.get("reason"), "a reason", 300)
        driver.is_active = active == "1"
        state = "activated" if driver.is_active else "deactivated"
        record("FLEET_DRIVER_AVAILABILITY", f"{driver.name} ({driver.employee_no}) {state}. {reason}")
        db.session.commit()
        flash("Driver availability saved.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("fleet.overview"))


@fleet.post("/fleet/dispatch/<int:key>")
@login_required
def assign_driver(key):
    require("fleet")
    item = db.get_or_404(ServiceRequest, key, with_for_update=True)
    if not item.vehicle_details:
        abort(404)
    try:
        if item.status not in ("Submitted", "Pending Approval", "Approved"):
            raise ValueError("Driver changes are available before checkout.")
        current = item.driver_dispatch
        raw = request.form.get("driver_id")
        if raw is None:
            raise ValueError("Choose an available driver or select Unassigned.")
        reason = text_field(request.form.get("reason"), "an assignment note", 300)
        if raw:
            trip = item.vehicle_details
            if not trip.vehicle_id:
                raise ValueError("Assign an available vehicle before selecting a driver.")
            select_vehicle(trip.vehicle_id, trip.departure_at, trip.return_at, trip.passengers, exclude_request=item.id)
            driver = validate_driver_slot(positive_integer(raw, "a driver"), item, trip.departure_at, trip.return_at)
            previous = current.driver.name if current else "Unassigned"
            if not current:
                current = DriverDispatch(request=item)
                db.session.add(current)
            current.driver = driver
            current.assigned_at = utcnow()
            current.assigned_by_id = current_user.id
            record("FLEET_DRIVER_ASSIGNED", f"{previous} → {driver.name}. {reason}", item.id)
            notify(item.requester_id, item.id, f"{item.reference_no}: {driver.name} is assigned as the driver.")
        elif current:
            record("FLEET_DRIVER_UNASSIGNED", f"{current.driver.name}. {reason}", item.id)
            db.session.delete(current)
            notify(item.requester_id, item.id, f"{item.reference_no}: the previous driver assignment was removed.")
        db.session.commit()
        flash("Driver assignment saved.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("requests_bp.track_request", request_id=item.id))


@fleet.get("/fleet/drivers/<int:key>")
@login_required
def driver_schedule(key):
    require("fleet")
    driver = db.get_or_404(FleetDriver, key)
    assignments = (
        DriverDispatch.query.join(VehicleRequest, VehicleRequest.request_id == DriverDispatch.request_id)
        .filter(DriverDispatch.driver_id == driver.id)
        .order_by(VehicleRequest.departure_at.desc(), DriverDispatch.request_id.desc())
    )
    return render_template("fleet_driver_schedule.html", driver=driver, page=paginate(assignments))


def add_service(vehicle):
    form = request.form
    completed = parse_date(form.get("service_date"), "service date")
    target_date = parse_date(form.get("next_date"), "next due date", optional=True)
    mileage = parse_mileage(form.get("odometer"))
    target_mileage = parse_mileage(form.get("next_odometer")) if form.get("next_odometer") else None
    if completed > date.today():
        raise ValueError("A completed service cannot have a future date.")
    if (target_date and target_date <= completed) or (target_mileage is not None and target_mileage <= mileage):
        raise ValueError("The next date and mileage must follow the completed service.")
    category = form.get("category")
    if category not in SERVICE_CATEGORIES:
        raise ValueError("Choose a service category.")
    details = text_field(form.get("details"), "service details", 500)
    checked_out = VehicleRequest.query.join(ServiceRequest).filter(
        VehicleRequest.vehicle_id == vehicle.id, ServiceRequest.status == "In Progress"
    ).first()
    if checked_out:
        raise ValueError("Record the vehicle return before logging completed service.")
    db.session.add(FleetServiceRecord(
        vehicle_id=vehicle.id, actor_id=current_user.id, service_date=completed, category=category,
        odometer=mileage, next_date=target_date, next_odometer=target_mileage, details=details,
    ))
    record("FLEET_SERVICE_LOGGED", f"{vehicle.plate_number}: {category} at {mileage} km on {completed}. {details}")


def report_incident(vehicle):
    form = request.form
    occurred_on = parse_date(form.get("occurred_on"), "incident date")
    if occurred_on > date.today():
        raise ValueError("An incident date cannot be in the future.")
    category = form.get("category")
    if category not in INCIDENT_CATEGORIES:
        raise ValueError("Choose an incident category.")
    summary = text_field(form.get("summary"), "a short incident title", 160)
    details = text_field(form.get("details"), "incident details", 1000)
    item = None
    if form.get("request_id"):
        key = positive_integer(form.get("request_id"), "the trip")
        item = db.get_or_404(ServiceRequest, key)
        if not item.vehicle_details or item.vehicle_details.vehicle_id != vehicle.id:
            raise ValueError("That trip is not linked to this vehicle.")
    db.session.add(FleetIncident(
        vehicle_id=vehicle.id, request_id=item.id if item else None, reporter_id=current_user.id,
        category=category, summary=summary, details=details, occurred_on=occurred_on,
    ))
    record("FLEET_INCIDENT_LOGGED", f"{vehicle.plate_number}: {category} · {summary}.", item.id if item else None)


@fleet.route("/fleet/vehicles/<int:key>", methods=["GET", "POST"])
@login_required
def vehicle_history(key):
    require("fleet")
    vehicle = db.get_or_404(Vehicle, key, with_for_update=request.method == "POST")
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "service":
                add_service(vehicle)
            elif action == "incident":
                report_incident(vehicle)
            elif action == "resolve":
                incident = db.get_or_404(
                    FleetIncident, positive_integer(request.form.get("incident_id"), "the incident"),
                    with_for_update=True,
                )
                if incident.vehicle_id != vehicle.id:
                    abort(404)
                if incident.resolved_at:
                    raise ValueError("This incident is already resolved.")
                incident.resolution = text_field(request.form.get("resolution"), "resolution details", 500)
                incident.resolved_at = utcnow()
                record("FLEET_INCIDENT_RESOLVED", f"{vehicle.plate_number}: {incident.summary}. {incident.resolution}",
                       incident.request_id)
            else:
                abort(400)
            db.session.commit()
            flash("Vehicle history updated.", "success")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        return redirect(url_for("fleet.vehicle_history", key=vehicle.id))
    records = FleetServiceRecord.query.filter_by(vehicle_id=key).order_by(
        FleetServiceRecord.service_date.desc(), FleetServiceRecord.id.desc()
    ).all()
    incidents = FleetIncident.query.filter_by(vehicle_id=key).order_by(
        FleetIncident.occurred_on.desc(), FleetIncident.id.desc()
    ).all()
    mileage = current_mileage(key)
    trip = None
    if request.args.get("trip", type=int):
        candidate = db.get_or_404(ServiceRequest, request.args.get("trip", type=int))
        if not candidate.vehicle_details or candidate.vehicle_details.vehicle_id != key:
            abort(404)
        trip = candidate
    return render_template(
        "fleet_vehicle_history.html", vehicle=vehicle, records=records, incidents=incidents,
        due=service_due(records, mileage), mileage=mileage, service_categories=SERVICE_CATEGORIES,
        incident_categories=INCIDENT_CATEGORIES, trip=trip, today=date.today().isoformat(),
    )


@fleet.app_context_processor
def fleet_template_helpers():
    return {"available_fleet_drivers": available_drivers}
