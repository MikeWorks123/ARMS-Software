from flask import abort, request
from flask_login import current_user
from sqlalchemy import func

from app.models import InventoryItem, User, Vehicle
from app.services.access import allowed, require
from app.services.listing import search
from app.services.custom_fields import filter_records


def inventory_listing():
    can_manage = allowed("supplies")
    if not can_manage and current_user.role != "staff":
        abort(403)
    query = InventoryItem.query
    if not can_manage:
        query = query.filter_by(is_active=True)
    query = search(query, InventoryItem.name, InventoryItem.sku)
    active = request.args.get("active")
    if active in ("1", "0"):
        query = query.filter_by(is_active=active == "1")
    available = func.coalesce(InventoryItem.quantity_on_hand, 0) - InventoryItem.reserved_quantity
    stock = request.args.get("stock")
    if stock == "low":
        query = query.filter(available <= InventoryItem.reorder_level)
    elif stock == "out":
        query = query.filter(available <= 0)
    elif stock == "available":
        query = query.filter(InventoryItem.is_active.is_(True), available > 0)
    orders = {"name_desc": InventoryItem.name.desc(), "stock": available.asc()}
    order = orders.get(request.args.get("order"), InventoryItem.name.asc())
    return filter_records('inventory', query).order_by(order, InventoryItem.id)


def vehicles_listing():
    require("fleet")
    query = search(Vehicle.query, Vehicle.plate_number, Vehicle.vehicle_name, Vehicle.vehicle_type)
    active = request.args.get("active")
    if active in ("1", "0"):
        query = query.filter_by(is_active=active == "1")
    seats = request.args.get("seats", type=int)
    if seats:
        query = query.filter(Vehicle.capacity >= seats)
    orders = {"name": Vehicle.vehicle_name.asc(), "capacity": Vehicle.capacity.desc()}
    order = orders.get(request.args.get("order"), Vehicle.plate_number.asc())
    return filter_records('vehicles', query).order_by(order, Vehicle.id)


def users_listing():
    require("admin")
    query = search(User.query, User.name, User.email)
    department = request.args.get("department", type=int)
    if department:
        query = query.filter_by(department_id=department)
    active = request.args.get("active")
    if active in ("1", "0"):
        query = query.filter_by(is_active=active == "1")
    return filter_records('users', query).order_by(User.name, User.id)
