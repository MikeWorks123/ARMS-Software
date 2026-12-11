from sqlalchemy import func, or_, select

from app.fleet_models import VehicleMaintenanceHold
from app.models import MaintenanceWindow, ServiceRequest, Vehicle, VehicleRequest

BOOKED_STATUSES = ("Submitted", "Pending Approval", "Approved", "In Progress")


def available_vehicles(start, end, passengers, exclude_request=None):
    overlap = select(VehicleRequest.id).join(
        ServiceRequest, ServiceRequest.id == VehicleRequest.request_id
    ).where(
        VehicleRequest.vehicle_id == Vehicle.id,
        ServiceRequest.status.in_(BOOKED_STATUSES),
        VehicleRequest.departure_at < end,
        or_(VehicleRequest.return_at > start,
            (ServiceRequest.status == "In Progress") & (VehicleRequest.return_at < func.now())),
    )
    if exclude_request is not None:
        overlap=overlap.where(ServiceRequest.id!=exclude_request)
    maintenance=select(MaintenanceWindow.id).where(MaintenanceWindow.vehicle_id==Vehicle.id,
        MaintenanceWindow.start<end,MaintenanceWindow.end>start).exists()
    open_hold = select(VehicleMaintenanceHold.id).where(
        VehicleMaintenanceHold.vehicle_id == Vehicle.id,
        VehicleMaintenanceHold.cleared_at.is_(None),
    ).exists()
    return Vehicle.query.filter(
        Vehicle.is_active.is_(True),
        Vehicle.capacity >= passengers,
        ~overlap.exists(),
        ~maintenance,
        ~open_hold,
    ).order_by(Vehicle.vehicle_name, Vehicle.plate_number)


def select_vehicle(vehicle_id, start, end, passengers, exclude_request=None):
    # Take the lock before querying bookings. A waiting PostgreSQL transaction
    # then sees the booking committed by the previous holder.
    vehicle = Vehicle.query.filter_by(id=vehicle_id).with_for_update().one_or_none()
    if vehicle is None or not available_vehicles(start, end, passengers, exclude_request).filter_by(id=vehicle_id).first():
        raise ValueError("That vehicle is unavailable for these times and passenger count. Choose another vehicle.")
    return vehicle
