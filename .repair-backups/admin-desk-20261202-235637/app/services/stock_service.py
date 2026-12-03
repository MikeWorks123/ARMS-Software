from app.models import InventoryItem, SuppliesRequestItem
from extensions import db


def reserve_supplies(details, quantities):
    # Acquire stock rows in the same order for every multi-item request.
    for item_id, quantity in sorted(quantities.items()):
        item = InventoryItem.query.filter_by(id=item_id).with_for_update().one_or_none()
        if not item or not item.is_active or item.available_quantity < quantity:
            label = item.name if item and item.is_active else "The selected item"
            raise ValueError(f"{label} has insufficient available stock. Update your selection.")
        item.reserved_quantity += quantity
        db.session.add(SuppliesRequestItem(
            supplies_request_id=details.id, inventory_item_id=item.id,
            item_name=item.name, unit=item.unit, quantity=quantity,
        ))
    details.holds_stock = True


def settle_supplies(details, approved):
    if not details or not details.holds_stock:
        return
    for line in sorted(details.items, key=lambda row: row.inventory_item_id):
        item = InventoryItem.query.filter_by(id=line.inventory_item_id).with_for_update().one()
        item.reserved_quantity -= line.quantity
        if approved:
            item.quantity_on_hand -= line.quantity
    details.holds_stock = False
