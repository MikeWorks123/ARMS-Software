
from uuid import uuid4
from extensions import db
from app.models import (
    ServiceRequest, VehicleRequest, TravelRequest,
    SuppliesRequest, SuppliesRequestItem, ActivityLog, InventoryItem
)


def create_request(user, data):
    request_type = data["request_type"]

    if request_type not in ("vehicle", "travel", "supplies"):
        raise ValueError("Invalid request type")

    reference = "REQ-" + uuid4().hex[:10].upper()

    item = ServiceRequest(
        reference_no=reference,
        request_type=request_type,
        title=data["title"],
        description=data.get("description"),
        requester_id=user.id,
        department_id=user.department_id,
        status="Submitted"
    )

    db.session.add(item)
    db.session.flush()

    if request_type == "vehicle":
        details = VehicleRequest(
            request_id=item.id,
            destination=data["destination"],
            purpose=data["purpose"],
            departure_at=data["departure_at"],
            return_at=data["return_at"],
            passengers=data["passengers"],
            vehicle_type=data.get("vehicle_type"),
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

        for row in data["items"]:
            if row.get("inventory_item_id") and not db.session.get(InventoryItem, row["inventory_item_id"]):
                raise ValueError("Unknown inventory item.")
            db.session.add(SuppliesRequestItem(
                supplies_request_id=details.id,
                inventory_item_id=row.get("inventory_item_id"),
                item_name=row["item_name"],
                quantity=row["quantity"],
                unit=row.get("unit", "pcs")
            ))

    db.session.add(ActivityLog(
        request_id=item.id,
        user_id=user.id,
        action="REQUEST_CREATED",
        details="Request submitted"
    ))

    db.session.commit()

    return item
