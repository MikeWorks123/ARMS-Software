
from uuid import uuid4
from flask import current_app
from app.desk import service_due
from app.services.finance import allocate
from app.services.reviews import start_review
from app.services.custom_fields import save_values
from app.services.stock_service import reserve_supplies
from app.services.vehicle_service import select_vehicle
from extensions import db
from app.models import (
    ServiceRequest, VehicleRequest, TravelRequest,
    SuppliesRequest, ActivityLog, utcnow
)


def create_request(user, data):
    request_type = data["request_type"]

    if request_type not in ("vehicle", "travel", "supplies"):
        raise ValueError("Invalid request type")

    reference = "REQ-" + uuid4().hex[:10].upper()

    created_at = utcnow()
    item = ServiceRequest(
        reference_no=reference,
        request_type=request_type,
        title=data["title"],
        description=data.get("description"),
        requester_id=user.id,
        department_id=user.department_id,
        status="Submitted",
        created_at=created_at,
        due_at=service_due(request_type, created_at)
    )

    db.session.add(item)
    db.session.flush()

    if request_type == "vehicle":
        vehicle = select_vehicle(data["vehicle_id"], data["departure_at"], data["return_at"], data["passengers"])
        details = VehicleRequest(
            vehicle_id=vehicle.id,
            request_id=item.id,
            destination=data["destination"],
            purpose=data["purpose"],
            departure_at=data["departure_at"],
            return_at=data["return_at"],
            passengers=data["passengers"],
            vehicle_type=vehicle.vehicle_type,
            driver_required=data.get("driver_required", True)
        )
        db.session.add(details)

    elif request_type == "travel":
        details = TravelRequest(
            request_id=item.id,
            destination=data["destination"],
            purpose=data["purpose"],
            departure_date=data["departure_date"],
            return_date=data["return_date"],
            transportation=data.get("transportation"),
            accommodation=data.get("accommodation", False),
            estimated_cost=data.get("estimated_cost", 0)
        )
        db.session.add(details)

    elif request_type == "supplies":
        details = SuppliesRequest(
            request_id=item.id,
            required_date=data["required_date"],
            justification=data.get("justification")
        )
        db.session.add(details)
        db.session.flush()

        reserve_supplies(details, data["items"])

    db.session.add(ActivityLog(
        request_id=item.id,
        user_id=user.id,
        action="REQUEST_CREATED",
        details="Request submitted"
    ))

    db.session.flush()
    allocate(item, user, data)
    save_values('requests', item, data.get('custom_values', {}))
    if not current_app.config.get("POWER_AUTOMATE_URL"):
        db.session.flush()
        start_review(item)
    db.session.commit()

    return item
