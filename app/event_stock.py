from datetime import date
import re

from app.event_stock_models import EventInventoryLine, EventWishlist
from app.inventory_units import equivalent_units
from app.models import InventoryItem
from app.requests.validation import positive_integer, text_field
from app.services.stock_service import change_stock
from app.stock_models import PurchaseOrder
from extensions import db


EDITABLE_WISHLIST = ("Pending Manager", "Approved", "Sourcing")


def inventory_options():
    return InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name, InventoryItem.id).all()


def _record(event, user, action, details):
    if user is not None:
        from app.event_workflow import record_event
        record_event(event, user, action, details)


def _stock(item_id):
    return InventoryItem.query.filter_by(id=item_id).populate_existing().with_for_update().one_or_none()


def _active_lines(event):
    return [line for line in event.inventory_lines if line.active]


def _inventory_value(inventory_id, description, quantity, essential, reusable, desired_unit):
    count = positive_integer(quantity, "item quantity")
    if inventory_id:
        identifier = positive_integer(inventory_id, "inventory item")
        item = db.session.get(InventoryItem, identifier)
        if item is None or not item.is_active:
            raise ValueError("Select an active inventory item.")
        return dict(
            inventory_id=item.id, description=item.name, unit=item.unit or "pcs", quantity=count,
            essential=essential, reusable=reusable, catalog_requested=True,
        )
    return dict(
        inventory_id=None, description=text_field(description, "the wishlist item name", 180),
        unit=text_field(desired_unit, "item unit", 30, required=False) or None,
        quantity=count, essential=essential, reusable=reusable, catalog_requested=False,
    )


def _sync_wishlist(line, shortage):
    wishlist = line.wishlist
    if not shortage:
        if wishlist and wishlist.status in EDITABLE_WISHLIST:
            wishlist.status = "Fulfilled"
        return
    if wishlist is None:
        line.wishlist = EventWishlist(quantity=shortage, status="Pending Manager")
        return
    if wishlist.status in ("Cancelled", "Fulfilled") or (wishlist.status == "Declined" and shortage > wishlist.quantity):
        wishlist.status = "Pending Manager"
        wishlist.purchase_order = None
        wishlist.expected_on = None
        wishlist.note = None
    wishlist.quantity = shortage


def add_event_line(event, *, inventory_id=None, description=None, quantity, essential=False,
                   reusable=False, desired_unit=None):
    value = _inventory_value(inventory_id, description, quantity, essential, reusable, desired_unit)
    line = EventInventoryLine(event=event, **value, active=True, reserved=0, issued=0, returned=0, written_off=0)
    db.session.add(line)
    item = db.session.get(InventoryItem, line.inventory_id) if line.inventory_id else None
    available = item.available_quantity if item else 0
    _sync_wishlist(line, max(0, line.quantity - available))
    return line


def _form_lines(form, existing):
    candidates = []
    seen = set()
    groups = (("stock", "item"), ("wish", "name"))
    for category, selection in groups:
        keys = form.getlist(category + "_key[]")
        if len(keys) > 40 or len(keys) != len(set(keys)):
            raise ValueError("Enter up to 40 distinct lines in each inventory section.")
        for key in keys:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key):
                raise ValueError("Invalid inventory row.")
            def field(suffix):
                return form.get(f"{category}_{suffix}_{key}")
            raw_item = field(selection)
            raw_quantity = field("quantity")
            if not raw_item and not raw_quantity:
                continue
            if category == "stock" and not raw_item:
                raise ValueError("Choose an item for every stock line.")
            inventory_id = raw_item if category == "stock" else None
            count = positive_integer(raw_quantity, "item quantity")
            essential = field("essential") in ("on", "true", "1")
            reusable = field("returnable") in ("on", "true", "1")
            previous = existing.get(str(inventory_id)) if inventory_id else None
            if previous and previous.quantity == count and previous.essential == essential and previous.reusable == reusable:
                value = _line_values(previous)
            else:
                value = _inventory_value(inventory_id, raw_item, count, essential, reusable, field("unit"))
            dedupe_key = ("stock", value["inventory_id"]) if inventory_id else ("wish", value["description"].casefold())
            if dedupe_key in seen:
                raise ValueError("Each inventory or wishlist item can appear only once on an event.")
            seen.add(dedupe_key)
            candidates.append(value)
    return candidates


def _form_key(values):
    return values["inventory_id"], values["description"].casefold(), values["unit"], values["quantity"], values["essential"], values["reusable"]


def _line_values(line):
    return {
        "inventory_id": line.inventory_id if line.catalog_requested else None,
        "description": line.description, "unit": line.unit, "quantity": line.quantity,
        "essential": line.essential, "reusable": line.reusable, "catalog_requested": line.catalog_requested,
    }


def replace_event_lines(event, form, user=None):
    current = _active_lines(event)
    existing = {str(line.inventory_id): line for line in current if line.catalog_requested}
    values = _form_lines(form, existing)
    if event.venue_id is not None:
        from app.event_venue import plan_venue_demand
        values = plan_venue_demand(event, values)
    old = {_form_key(_line_values(line)): line for line in current}
    new = {_form_key(value): value for value in values}
    if old.keys() == new.keys():
        return
    check_event_reschedule(event)
    _release_lines(event, [line for key, line in old.items() if key not in new], "Event inventory lines revised.", cancel=True)
    for key, line in old.items():
        if key not in new:
            line.active = False
    for key, value in new.items():
        if key in old:
            continue
        item = db.session.get(InventoryItem, value["inventory_id"]) if value["inventory_id"] else None
        line = EventInventoryLine(event=event, **value, active=True, reserved=0, issued=0, returned=0, written_off=0)
        db.session.add(line)
        available = item.available_quantity if item else 0
        _sync_wishlist(line, max(0, line.quantity - available))
    _record(event, user, "inventory_requested", f"Updated requested inventory ({len(values)} lines).")


def _event_reference(event):
    return f"Event {event.reference_no}"


def reserve_event_stock(event, user=None):
    """Allocate available stock in ID order so events and other stock requests share row locks."""
    lines = _active_lines(event)
    for line in sorted(lines, key=lambda entry: (entry.inventory_id or 0, entry.id)):
        if not line.remaining:
            continue
        item = _stock(line.inventory_id) if line.inventory_id else None
        if item and item.is_active and equivalent_units(item.unit, line.unit):
            amount = min(line.remaining, item.available_quantity)
            if amount:
                change_stock(item, kind="Reserved", reason=f"{_event_reference(event)} allocation.", reserved_delta=amount)
                line.reserved += amount
                _record(event, user, "inventory_reserved", f"Reserved {amount} {line.unit} of {line.description}.")
        _sync_wishlist(line, line.remaining)


def _release_lines(event, lines, note, cancel):
    for line in sorted(lines, key=lambda row: (row.inventory_id or 0, row.id or 0)):
        if line.reserved:
            change_stock(_stock(line.inventory_id), kind="Released",
                         reason=f"{_event_reference(event)}. {note}", reserved_delta=-line.reserved)
            line.reserved = 0
        if cancel and line.wishlist and line.wishlist.status in EDITABLE_WISHLIST:
            line.wishlist.status = "Cancelled"


def release_event_stock(event, *, cancel=False):
    """Release only unissued stock; any unreturned reusable stock remains accountable."""
    _release_lines(event, _active_lines(event), "Event cancelled." if cancel else "Event reopened for approval.", cancel)


def check_event_reschedule(event):
    if any(line.issued for line in _active_lines(event)):
        raise ValueError("This event cannot be revised after items have been picked up.")


def check_event_closeout(event):
    lines = _active_lines(event)
    if any(line.reserved or line.outstanding for line in lines):
        raise ValueError("Release unused reservations and record returns or write-offs before closing the event.")


def finish_event_stock(event):
    check_event_closeout(event)
    _release_lines(event, _active_lines(event), "Event closed.", cancel=True)


def essential_items_pending(event):
    return [line for line in _active_lines(event) if line.essential and line.remaining]


def move_line(event, line, action, form, user):
    if not line.active:
        raise ValueError("This inventory line is archived.")
    if action == "release":
        if not line.reserved:
            raise ValueError("This item has no reservation to release.")
        note = text_field(form.get("note"), "a release reason", 250)
        amount = line.reserved
        _release_lines(event, [line], note, cancel=True)
        if line.essential:
            event.override_reason = None
        _record(event, user, "inventory_released", f"Released {amount} {line.unit} of {line.description}. {note}")
        return
    count = positive_integer(form.get("quantity"), "quantity")
    if action == "pickup":
        if count > line.reserved:
            raise ValueError("Pickup exceeds the quantity reserved for this event.")
        change_stock(_stock(line.inventory_id), kind="Issued", reason=f"{_event_reference(event)} pickup.",
                     on_hand_delta=-count, reserved_delta=-count)
        line.reserved -= count
        line.issued += count
        _record(event, user, "inventory_issued", f"Picked up {count} {line.unit} of {line.description}.")
        return
    if action not in ("return", "write_off") or count > line.outstanding:
        raise ValueError("This action exceeds the outstanding reusable quantity.")
    note = text_field(form.get("note"), "the condition or write-off notes", 250, required=action == "write_off")
    if action == "return":
        item = _stock(line.inventory_id)
        if not equivalent_units(item.unit, line.unit):
            raise ValueError("The stock unit has changed since pickup. Inventory must reconcile the unit before recording returns.")
        change_stock(item, kind="Event return", reason=f"{_event_reference(event)} return.", on_hand_delta=count)
        line.returned += count
        detail = "Returned"
    else:
        line.written_off += count
        detail = "Wrote off"
    _record(event, user, "inventory_" + action, f"{detail} {count} {line.unit} of {line.description}. {note}".strip())


def wishlist_review(event, line, action, form, user):
    wishlist = line.wishlist
    if wishlist is None or wishlist.status != "Pending Manager" or action not in ("approve", "decline"):
        raise ValueError("This wishlist item is no longer waiting for a decision.")
    wishlist.note = text_field(form.get("note"), "a decision note", 500, required=action == "decline") or None
    wishlist.status = "Approved" if action == "approve" else "Declined"
    note_detail = f" {wishlist.note}" if wishlist.note else ""
    _record(event, user, "wishlist_" + action,
            f"{wishlist.status} {wishlist.quantity} of {line.description}.{note_detail}")


def source_wishlist(event, line, form, user):
    wishlist = line.wishlist
    if wishlist is None or wishlist.status not in ("Approved", "Sourcing"):
        raise ValueError("The Admin Manager must approve this wishlist item before sourcing.")
    substitute = form.get("substitute")
    if substitute:
        new_id = positive_integer(substitute, "matching inventory item")
        replacement = db.session.get(InventoryItem, new_id)
        if replacement is None or not replacement.is_active:
            raise ValueError("Choose an active inventory item.")
        if (line.reserved or line.issued) and line.inventory_id != new_id:
            raise ValueError("An inventory item cannot be replaced after allocation or pickup.")
        if line.unit and not equivalent_units(line.unit, replacement.unit):
            raise ValueError("The inventory item's unit must match the requested unit.")
        line.inventory_id = replacement.id
        line.unit = replacement.unit or "pcs"
    po_id = form.get("purchase_order")
    new_po = db.session.get(PurchaseOrder, positive_integer(po_id, "purchase order")) if po_id else None
    if po_id and (new_po is None or new_po.status == "Cancelled"):
        raise ValueError("Choose an open or received purchase order.")
    if new_po and line.inventory_id and not any(order_line.inventory_id == line.inventory_id for order_line in new_po.lines):
        raise ValueError("The purchase order does not contain the linked inventory item.")
    wishlist.purchase_order = new_po
    expected = form.get("expected_on")
    try:
        wishlist.expected_on = date.fromisoformat(expected) if expected else (new_po.expected_on if new_po else None)
    except ValueError:
        raise ValueError("Enter a valid expected date.") from None
    wishlist.note = text_field(form.get("note"), "a sourcing note", 500, required=False) or None
    wishlist.status = "Sourcing"
    po_detail = f" Linked purchase order {new_po.reference}." if new_po else ""
    item_detail = f" Linked inventory item {replacement.name}." if substitute else ""
    expected_detail = f" Expected {wishlist.expected_on}." if wishlist.expected_on else ""
    note_detail = f" {wishlist.note}" if wishlist.note else ""
    _record(event, user, "wishlist_sourcing",
            f"Sourcing {line.description}.{po_detail}{item_detail}{expected_detail}{note_detail}")