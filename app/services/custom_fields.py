from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from flask import abort, request
from flask_login import current_user
from sqlalchemy import String, cast, select

from app.custom_models import CustomColumn, CustomColumnView, CustomValue
from app.employee_models import Employee
from app.finance_models import CostCenter, TravelSettlement
from app.fleet_models import FleetDriver
from app.models import ApprovalRule, InventoryItem, ServiceRequest, User, Vehicle
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed, visible_requests
from app.stock_models import PurchaseOrder
from extensions import db

FIELD_TYPES = {
    "text": "Text", "number": "Number", "currency": "Currency",
    "date": "Date", "datetime": "Date and time", "choice": "Choice",
    "boolean": "Yes/No", "link": "Link",
}


@dataclass(frozen=True)
class Collection:
    label: str
    model: type
    area: str
    endpoint: str
    record_attr: str = "id"


COLLECTIONS = {
    "inventory": Collection("Inventory", InventoryItem, "supplies", "admin.inventory"),
    "vehicles": Collection("Vehicles", Vehicle, "fleet", "admin.vehicles"),
    "users": Collection("User Directory", User, "admin", "operations.people"),
    "employees": Collection("Employee Directory", Employee, "admin", "admin.employees", "employee_id"),
    "requests": Collection("Requests", ServiceRequest, "admin", "requests_bp.list_requests"),
    "purchase_orders": Collection("Purchase Orders", PurchaseOrder, "supplies", "stock.overview"),
    "fleet_drivers": Collection("Driver Roster", FleetDriver, "fleet", "fleet.overview"),
    "approval_rules": Collection("Approval Rules", ApprovalRule, "admin", "operations.rules"),
    "travel_settlements": Collection("Travel Settlements", TravelSettlement, "finance", "finance.travel_queue"),
    "cost_centers": Collection("Cost Centers", CostCenter, "finance", "finance.budgets"),
}
REQUEST_AREAS = {"vehicle": "fleet", "supplies": "supplies", "travel": "finance"}


def can_view_list(key):
    if key == "requests":
        return current_user.is_authenticated
    return allowed(COLLECTIONS[key].area) or (key == "inventory" and current_user.role == "staff")


def can_manage_list(key):
    return allowed(COLLECTIONS[key].area)


def can_edit_record(key, row):
    if key == "requests":
        return allowed(REQUEST_AREAS.get(row.request_type, "admin")) or (
            row.requester_id == current_user.id and row.status in ("Draft", "Submitted")
        )
    if key == "users" and row.role == "super_admin" and current_user.role != "super_admin":
        return False
    return can_manage_list(key)


def record_key(key, row):
    return str(getattr(row, COLLECTIONS[key].record_attr))


def record_query(key):
    if key == "requests":
        return visible_requests(current_user)
    query = COLLECTIONS[key].model.query
    if key == "inventory" and not can_manage_list(key):
        query = query.filter_by(is_active=True)
    return query


def record_for(key, value, lock=False):
    model = COLLECTIONS[key]
    identifier = value if key == "employees" else positive_integer(value, "record ID")
    query = record_query(key).filter(getattr(model.model, model.record_attr) == identifier)
    if lock:
        query = query.with_for_update()
    row = query.one_or_none()
    if row is None:
        abort(404)
    return row


def definitions(key, *, archived=False):
    query = CustomColumn.query.filter_by(collection=key)
    if not archived:
        query = query.filter_by(active=True)
    return query.order_by(CustomColumn.id).all()


def normalize_value(column, raw):
    value = text_field(raw, column.label, 1000, required=False)
    if not value:
        return ""
    try:
        if column.kind in ("number", "currency"):
            places = 2 if column.kind == "currency" else 6
            number = Decimal(value)
            if (not number.is_finite() or abs(number) >= 10**12
                    or number != number.quantize(Decimal(10) ** -places)):
                raise ValueError
            if not number:
                number = Decimal(0)
            return format(number, '.2f') if places == 2 else format(number.normalize(), 'f')
        if column.kind == "date":
            return date.fromisoformat(value).isoformat()
        if column.kind == "datetime":
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None or len(value) < 16:
                raise ValueError
            return parsed.isoformat(timespec="minutes")
        if column.kind == "boolean":
            options = ("Yes", "No")
        elif column.kind == "choice":
            options = column.choices
        else:
            options = None
        if options is not None:
            match = next((option for option in options if option.casefold() == value.casefold()), None)
            if match is None:
                raise ValueError
            return match
        if column.kind == "link":
            url = urlsplit(value)
            if (url.scheme.lower() not in ('http', 'https') or not url.hostname or url.username or url.password
                    or any(char.isspace() for char in value)):
                raise ValueError
        return value
    except (ValueError, InvalidOperation):
        raise ValueError(f"Enter a valid {FIELD_TYPES[column.kind].lower()} for {column.label}.") from None


def form_values(key, form):
    return {column.id: normalize_value(column, form[f"custom_{column.id}"])
            for column in definitions(key) if f"custom_{column.id}" in form}


def save_values(key, row, values):
    if not values:
        return []
    key_value = record_key(key, row)
    existing = {entry.column_id: entry for entry in CustomValue.query.filter(
        CustomValue.record_key == key_value, CustomValue.column_id.in_(values)
    )}
    changed = []
    for column_id, value in values.items():
        old = existing.get(column_id)
        if old and old.value == value:
            continue
        if old:
            if value:
                old.value = value
            else:
                db.session.delete(old)
        elif value:
            db.session.add(CustomValue(column_id=column_id, record_key=key_value, value=value))
        else:
            continue
        changed.append(column_id)
    return changed


def stored_values(keys, columns):
    if not keys or not columns:
        return {}
    data = {}
    query = CustomValue.query.filter(CustomValue.column_id.in_([item.id for item in columns]),
                                     CustomValue.record_key.in_(keys))
    for value in query:
        data.setdefault(value.record_key, {})[value.column_id] = value.value
    return data


def visible_columns(key, all_columns=None):
    columns = definitions(key) if all_columns is None else all_columns
    view = db.session.get(CustomColumnView, (current_user.id, key))
    if not view:
        return columns
    ranks = {column_id: index for index, column_id in enumerate(view.order_ids)}
    return sorted((column for column in columns if column.id not in view.hidden_ids),
                  key=lambda column: (ranks.get(column.id, len(ranks)), column.id))


def export_values(key, pairs, columns):
    """Append fields in bounded batches to avoid one query per record."""
    from itertools import islice

    rows = iter(pairs)
    while batch := list(islice(rows, 150)):
        keys = [record_key(key, item) for item, _ in batch]
        values = stored_values(keys, columns)
        for code, (_, row) in zip(keys, batch):
            extras = values.get(code, {})
            yield (*row, *(extras.get(column.id) for column in columns))


def table_data(key, rows):
    all_columns = definitions(key)
    columns = visible_columns(key, all_columns)
    keys = [record_key(key, row) for row in rows]
    values = stored_values(keys, all_columns)
    return {"key": key, "all_columns": all_columns, "columns": columns, "values": values,
            "can_manage": can_manage_list(key)}


def filter_records(key, query):
    field_id = request.args.get(f"custom_{key}", type=int)
    value = request.args.get(f"value_{key}", "").strip()
    if not field_id or not value:
        return query
    column = CustomColumn.query.filter_by(id=field_id, collection=key, active=True).first()
    if column is None:
        abort(400, description="Choose an active custom column on this list.")
    try:
        value = normalize_value(column, value)
    except ValueError as exc:
        abort(400, description=str(exc))
    matching = select(CustomValue.record_key).where(CustomValue.column_id == field_id)
    comparison = (CustomValue.value.icontains(value, autoescape=True) if column.kind == "text"
                  else CustomValue.value == value)
    model = COLLECTIONS[key]
    return query.filter(cast(getattr(model.model, model.record_attr), String).in_(matching.where(comparison)))
