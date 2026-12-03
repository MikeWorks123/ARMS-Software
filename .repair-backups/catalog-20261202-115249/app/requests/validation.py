import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def text_field(value, label, limit=None, required=True):
    if not isinstance(value, str):
        value = ""
    value = value.strip()
    if required and not value:
        raise ValueError(f"Enter {label}.")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value) or (limit and len(value) > limit):
        raise ValueError(f"Invalid {label}.")
    return value


def positive_integer(value, label):
    if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError(f"Enter a positive whole number for {label}.")
    value = int(value)
    if not 1 <= value <= 2147483647:
        raise ValueError(f"Invalid {label}.")
    return value


def supplied_items(form):
    if "item_name" in form:
        names, quantities, units = (form.getlist(k) for k in ("item_name", "quantity", "unit"))
        if len(names) != len(quantities) or len(names) != len(units):
            raise ValueError("Check each supplies item.")
        rows = [dict(item_name=n, quantity=q, unit=u) for n, q, u in zip(names, quantities, units)]
    else:
        rows = json.loads(form.get("items_json") or "[]")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Add at least one supplies item.")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Check each supplies item.")
        row["quantity"] = positive_integer(row.get("quantity"), "quantity")
        row["item_name"] = text_field(row.get("item_name"), "item name", 180)
        row["unit"] = text_field(row.get("unit") or "pcs", "unit", 30)
        if row.get("inventory_item_id") is not None:
            row["inventory_item_id"] = positive_integer(row["inventory_item_id"], "inventory item")
    return rows


def parse_request(kind, form):
    data = dict(request_type=kind, title=text_field(form.get("title"), "a title", 200),
                description=text_field(form.get("description"), "description", required=False))
    if kind in ("vehicle", "travel"):
        data["destination"] = text_field(form.get("destination"), "a destination", 250)
        data["purpose"] = text_field(form.get("purpose"), "a purpose")
    if kind == "vehicle":
        data["passengers"] = positive_integer(form.get("passengers"), "passengers")
        data["departure_at"] = datetime.fromisoformat(form.get("departure_at", ""))
        data["return_at"] = datetime.fromisoformat(form.get("return_at", ""))
        if data["return_at"] <= data["departure_at"]:
            raise ValueError("Return must be after departure.")
        data["vehicle_type"] = text_field(form.get("vehicle_type"), "vehicle type", 80, required=False)
        data["driver_required"] = form.get("driver_required") == "on"
    elif kind == "travel":
        data["departure_date"] = date.fromisoformat(form.get("departure_date", ""))
        data["return_date"] = date.fromisoformat(form.get("return_date", ""))
        if data["return_date"] < data["departure_date"]:
            raise ValueError("Return must be on or after departure.")
        try:
            cost = Decimal(form.get("estimated_cost") or "0")
            if not cost.is_finite() or not 0 <= cost < 10**10 or cost != cost.quantize(Decimal("0.01")):
                raise InvalidOperation
        except InvalidOperation:
            raise ValueError("Enter a nonnegative cost with at most two decimal places.") from None
        data.update(estimated_cost=cost, accommodation=form.get("accommodation") == "on",
                    transportation=text_field(form.get("transportation"), "transportation", 100, required=False))
    else:
        data["required_date"] = date.fromisoformat(form.get("required_date", ""))
        data["justification"] = text_field(form.get("justification"), "a justification", required=False)
        data["items"] = supplied_items(form)
    return data
