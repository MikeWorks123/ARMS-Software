from calendar import month_abbr
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.fleet_models import FleetIncident, FleetServiceRecord
from app.models import Handover, ServiceRequest, Vehicle, VehicleRequest
from app.services.vehicle_service import BOOKED_STATUSES
from extensions import db

# RequestHub's booking calendar uses Philippine Standard Time (UTC+08:00).
# This also works on Windows installations without Python's tzdata package.
MANILA = timezone(timedelta(hours=8), "Asia/Manila")


def _aware(value, default_timezone):
    return value if value.tzinfo else value.replace(tzinfo=default_timezone)


def _handover_id(kind, *, first=False):
    occurred = Handover.occurred_at.asc() if first else Handover.occurred_at.desc()
    identifier = Handover.id.asc() if first else Handover.id.desc()
    return (
        select(Handover.id)
        .where(Handover.request_id == VehicleRequest.request_id, Handover.kind == kind)
        .order_by(occurred, identifier)
        .limit(1)
        .correlate(VehicleRequest)
        .scalar_subquery()
    )


def _completed_trips(start, end, vehicle_id):
    checkout = aliased(Handover)
    returned = aliased(Handover)
    trips = (
        select(
            VehicleRequest.vehicle_id,
            checkout.occurred_at.label("checked_out_at"),
            checkout.mileage.label("checkout_km"),
            returned.occurred_at.label("returned_at"),
            returned.mileage.label("return_km"),
        )
        .select_from(VehicleRequest)
        .join(ServiceRequest, ServiceRequest.id == VehicleRequest.request_id)
        .join(returned, returned.id == _handover_id("Return"))
        .outerjoin(checkout, checkout.id == _handover_id("Checkout", first=True))
        .where(
            VehicleRequest.vehicle_id.is_not(None),
            ServiceRequest.status == "Completed",
            returned.occurred_at >= start,
            returned.occurred_at < end,
        )
    )
    if vehicle_id is not None:
        trips = trips.where(VehicleRequest.vehicle_id == vehicle_id)
    return db.session.execute(trips.execution_options(yield_per=250))


def _event_counts(model, date_column, start, end, vehicle_id):
    query = select(date_column, func.count()).where(date_column >= start, date_column < end)
    if vehicle_id is not None:
        query = query.where(model.vehicle_id == vehicle_id)
    counts = [0] * 12
    for day, count in db.session.execute(query.group_by(date_column)):
        counts[day.month - 1] += count
    return counts


def fleet_metrics(year, vehicle_id=None):
    """Summarize named vehicles and their local-calendar records for an admin dashboard.

    Booked trips use scheduled departure. Completed counts, distance, and hours use
    the recorded return, so a trip can appear in different months in these series.
    """
    if not 2 <= year <= 9998:
        raise ValueError("Choose a valid reporting year.")
    january = date(year, 1, 1)
    following_january = date(year + 1, 1, 1)
    booking_start = datetime(year, 1, 1, tzinfo=MANILA)
    booking_end = datetime(year + 1, 1, 1, tzinfo=MANILA)
    handover_start = booking_start.astimezone(timezone.utc)
    handover_end = booking_end.astimezone(timezone.utc)
    if db.engine.dialect.name == "sqlite":
        # SQLite stores scheduled wall-clock times and UTC event times as
        # different kinds of naive datetimes. PostgreSQL retains the instants.
        booking_start = booking_start.replace(tzinfo=None)
        booking_end = booking_end.replace(tzinfo=None)
        handover_start = handover_start.replace(tzinfo=None)
        handover_end = handover_end.replace(tzinfo=None)

    catalog = select(Vehicle).order_by(Vehicle.plate_number)
    bookings = (
        select(VehicleRequest.vehicle_id, VehicleRequest.departure_at)
        .join(ServiceRequest, ServiceRequest.id == VehicleRequest.request_id)
        .where(
            VehicleRequest.vehicle_id.is_not(None),
            VehicleRequest.departure_at >= booking_start,
            VehicleRequest.departure_at < booking_end,
            ServiceRequest.status.in_((*BOOKED_STATUSES, "Completed")),
        )
    )
    if vehicle_id is not None:
        catalog = catalog.where(Vehicle.id == vehicle_id)
        bookings = bookings.where(VehicleRequest.vehicle_id == vehicle_id)

    breakdown = {
        vehicle.id: {
            "id": vehicle.id,
            "plate": vehicle.plate_number,
            "name": vehicle.vehicle_name or vehicle.plate_number,
            "active": bool(vehicle.is_active),
            "booked": 0,
            "completed": 0,
            "hours": 0.0,
            "distance_km": 0,
        }
        for vehicle in db.session.scalars(catalog)
    }
    booked, completed, usage_hours = [0] * 12, [0] * 12, [0.0] * 12
    for key, departure in db.session.execute(bookings.execution_options(yield_per=250)):
        if key not in breakdown:
            continue
        month = _aware(departure, MANILA).astimezone(MANILA).month - 1
        booked[month] += 1
        breakdown[key]["booked"] += 1

    counted_hours, counted_mileage = 0, 0
    for trip in _completed_trips(handover_start, handover_end, vehicle_id):
        if trip.vehicle_id not in breakdown:
            continue
        returned = _aware(trip.returned_at, timezone.utc)
        month = returned.astimezone(MANILA).month - 1
        vehicle = breakdown[trip.vehicle_id]
        completed[month] += 1
        vehicle["completed"] += 1
        if trip.checked_out_at is None:
            continue
        elapsed = returned - _aware(trip.checked_out_at, timezone.utc)
        if elapsed < timedelta(0):
            continue
        hours = elapsed.total_seconds() / 3600
        usage_hours[month] += hours
        vehicle["hours"] += hours
        counted_hours += 1
        if trip.checkout_km is not None and trip.return_km is not None and trip.return_km >= trip.checkout_km >= 0:
            vehicle["distance_km"] += trip.return_km - trip.checkout_km
            counted_mileage += 1

    maintenance = _event_counts(FleetServiceRecord, FleetServiceRecord.service_date, january, following_january, vehicle_id)
    incidents = _event_counts(FleetIncident, FleetIncident.occurred_on, january, following_january, vehicle_id)
    open_incidents = select(func.count()).select_from(FleetIncident).where(
        FleetIncident.occurred_on >= january,
        FleetIncident.occurred_on < following_january,
        FleetIncident.resolved_at.is_(None),
    )
    if vehicle_id is not None:
        open_incidents = open_incidents.where(FleetIncident.vehicle_id == vehicle_id)

    return {
        "months": list(month_abbr)[1:],
        "monthly": {
            "booked": booked,
            "completed": completed,
            "hours": usage_hours,
            "maintenance": maintenance,
            "incidents": incidents,
        },
        "kpis": {
            "active_vehicles": sum(vehicle["active"] for vehicle in breakdown.values()),
            "booked_trips": sum(booked),
            "completed_trips": sum(completed),
            "vehicle_hours": sum(usage_hours),
            "distance_km": sum(vehicle["distance_km"] for vehicle in breakdown.values()),
            "trips_with_hours": counted_hours,
            "trips_with_distance": counted_mileage,
            "maintenance_records": sum(maintenance),
            "incidents": sum(incidents),
            "open_incidents": db.session.scalar(open_incidents),
        },
        "vehicles": list(breakdown.values()),
    }
