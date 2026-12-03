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
    ids = form.getlist("inventory_item_id")
    quantities = form.getlist("quantity")
    if not ids or len(ids) != len(quantities):
        raise ValueError("Choose an available item and quantity for each line.")
    totals = {}
    for raw_id, raw_quantity in zip(ids, quantities):
        item_id = positive_integer(raw_id, "selected item")
        totals[item_id] = totals.get(item_id, 0) + positive_integer(raw_quantity, "quantity")
    return totals


def vehicle_window(form):
    try:
        start = datetime.fromisoformat(form.get("departure_at", ""))
        end = datetime.fromisoformat(form.get("return_at", ""))
    except ValueError:
        raise ValueError("Enter both departure and return times.") from None
    if start.tzinfo is not None or end.tzinfo is not None or end <= start:
        raise ValueError("Enter local times with the return after departure.")
    return start, end, positive_integer(form.get("passengers"), "passengers")


def parse_request(kind, form):
    data = dict(request_type=kind, title=text_field(form.get("title"), "a title", 200),
                description=text_field(form.get("description"), "description", required=False))
    if form.get("cost_center_id"):
        data["cost_center_id"] = positive_integer(form["cost_center_id"], "cost center")
    if kind in ("vehicle", "travel"):
        data["destination"] = text_field(form.get("destination"), "a destination", 250)
        data["purpose"] = text_field(form.get("purpose"), "a purpose")
    if kind == "vehicle":
        data["departure_at"], data["return_at"], data["passengers"] = vehicle_window(form)
        data["vehicle_id"] = positive_integer(form.get("vehicle_id"), "selected vehicle")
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
