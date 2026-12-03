
from sqlalchemy import and_
from app.models import ServiceRequest

def vehicle_is_available(start, end):
    overlapping = ServiceRequest.query.join(
        ServiceRequest.vehicle_details
    ).filter(
        ServiceRequest.status.in_([
            "Approved", "In Progress"
        ]),
        ServiceRequest.vehicle_details.has(
            and_(
                ServiceRequest.vehicle_details.property.mapper.class_.departure_at < end,
                ServiceRequest.vehicle_details.property.mapper.class_.return_at > start
            )
        )
    ).first()

    return overlapping is None
