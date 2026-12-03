from sqlalchemy import select

from app.models import ServiceRequest, Vehicle, VehicleRequest

BOOKED_STATUSES = ("Submitted", "Pending Approval", "Approved", "In Progress")


def available_vehicles(start, end, passengers):
    overlap = select(VehicleRequest.id).join(
        ServiceRequest, ServiceRequest.id == VehicleRequest.request_id
    ).where(
        VehicleRequest.vehicle_id == Vehicle.id,
        ServiceRequest.status.in_(BOOKED_STATUSES),
        VehicleRequest.departure_at < end,
        VehicleRequest.return_at > start,
    ).exists()
    return Vehicle.query.filter(
        Vehicle.is_active.is_(True), Vehicle.capacity >= passengers, ~overlap
    ).order_by(Vehicle.vehicle_name, Vehicle.plate_number)


def select_vehicle(vehicle_id, start, end, passengers):
    # Take the lock before querying bookings. A waiting PostgreSQL transaction
    # then sees the booking committed by the previous holder.
    vehicle = Vehicle.query.filter_by(id=vehicle_id).with_for_update().one_or_none()
    if vehicle is None or not available_vehicles(start, end, passengers).filter_by(id=vehicle_id).first():
        raise ValueError("That vehicle is unavailable for these times and passenger count. Choose another vehicle.")
    return vehicle
