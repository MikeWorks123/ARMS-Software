from collections import Counter

from flask import has_request_context
from flask_login import current_user

from app.models import Handover, InventoryItem, SuppliesRequestItem
from app.services.events import record
from app.stock_models import StockMovement
from extensions import db

MAX_STOCK = 2147483647


def locked_stock(item_id):
    return InventoryItem.query.filter_by(id=item_id).with_for_update().one()


def change_stock(item, *, kind, reason, on_hand_delta=0, reserved_delta=0, request_id=None, order_id=None):
    previous_quantity, previous_reserved = item.quantity_on_hand or 0, item.reserved_quantity
    quantity, reserved = previous_quantity + on_hand_delta, previous_reserved + reserved_delta
    if not 0 <= reserved <= quantity <= MAX_STOCK:
        raise ValueError("Stock would fall below its reservations or exceed the supported quantity.")
    item.quantity_on_hand = quantity
    item.reserved_quantity = reserved
    actor = current_user.id if has_request_context() and current_user.is_authenticated else None
    db.session.add(
        StockMovement(
            inventory_id=item.id, kind=kind, reason=reason, supply_request_id=request_id, order_id=order_id,
            actor_id=actor, on_hand_before=previous_quantity, on_hand_after=quantity,
            reserved_before=previous_reserved, reserved_after=reserved,
        )
    )
    if kind not in ("Reserved", "Issued", "Released"):
        action = {
            "Manual receipt": "STOCK_RECEIVED",
            "Manual adjustment": "STOCK_ADJUSTED",
        }.get(kind, "INVENTORY_" + kind.upper().replace(" ", "_"))
        record(
            action,
            f"{item.name} #{item.id}: {previous_quantity} → {quantity} {item.unit}. {reason}",
            request_id, actor=actor,
        )


def reserve_supplies(details, quantities):
    # Acquire stock rows in the same order for every multi-item request.
    for item_id, quantity in sorted(quantities.items()):
        item = InventoryItem.query.filter_by(id=item_id).with_for_update().one_or_none()
        if not item or not item.is_active or item.available_quantity < quantity:
            label = item.name if item and item.is_active else "The selected item"
            raise ValueError(f"{label} has insufficient available stock. Update your selection.")
        change_stock(
            item, kind="Reserved", reason="Stock held for a submitted request.",
            reserved_delta=quantity, request_id=details.request_id,
        )
        db.session.add(SuppliesRequestItem(
            supplies_request_id=details.id, inventory_item_id=item.id,
            item_name=item.name, unit=item.unit or "pcs", quantity=quantity, unit_cost=item.unit_cost or 0,
        ))
    details.holds_stock = True


def quantities_recorded(handovers, kind):
    totals = Counter()
    for handover in handovers:
        if handover.kind == kind and handover.line_id is not None:
            totals[handover.line_id] += handover.quantity
    return totals


def settle_supplies(details, approved, reason="Request cancelled or rejected."):
    # Approval keeps every uncollected unit reserved. Legacy requests with
    # holds_stock=False were already charged under the previous workflow.
    if not details or not details.holds_stock or approved:
        return
    pickups = Handover.query.filter_by(request_id=details.request_id, kind="Pickup").all()
    collected = quantities_recorded(pickups, "Pickup")
    for line in sorted(details.items, key=lambda row: row.inventory_item_id):
        remaining = line.quantity - collected[line.id]
        if remaining:
            change_stock(
                locked_stock(line.inventory_item_id), kind="Released", reason=reason,
                reserved_delta=-remaining, request_id=details.request_id,
            )
    details.holds_stock = False


def issue_pickup(request, line, quantity, collected_before):
    details = request.supplies_details
    if not details.holds_stock:
        return
    change_stock(
        locked_stock(line.inventory_item_id), kind="Issued", reason="Supplies collected.",
        on_hand_delta=-quantity, reserved_delta=-quantity, request_id=request.id,
    )
    # The caller adds the handover to the same transaction after this check.
    pickups = quantities_recorded(request.handovers, "Pickup")
    pickups[line.id] = collected_before + quantity
    if all(pickups[entry.id] == entry.quantity for entry in details.items):
        details.holds_stock = False
