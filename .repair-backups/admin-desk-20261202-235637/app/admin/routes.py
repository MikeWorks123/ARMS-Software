from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app.models import InventoryItem, Vehicle
from app.requests.validation import positive_integer, text_field
from app.services.events import record
from app.services.access import allowed, require
from app.services.listing import paginate, search
from app.services.reports import export_requests
from extensions import db

admin = Blueprint("admin", __name__)


def require_admin():
    if current_user.role not in ("admin", "super_admin"):
        abort(403)


@admin.get("/inventory")
@login_required
def inventory():
    if not allowed("supplies") and current_user.role != "staff":
        abort(403)
    query = InventoryItem.query
    if not allowed("supplies"):
        query = query.filter_by(is_active=True)
    query = search(query, InventoryItem.name, InventoryItem.sku)
    status = request.args.get("active")
    if status in ("1","0"):
        query = query.filter_by(is_active=status=="1")
    available = InventoryItem.quantity_on_hand - InventoryItem.reserved_quantity
    stock = request.args.get("stock")
    if stock=="low":
        query=query.filter(available<=InventoryItem.reorder_level)
    elif stock=="out":
        query=query.filter(available<=0)
    elif stock=="available":
        query=query.filter(InventoryItem.is_active.is_(True), available>0)
    sorts={"name":InventoryItem.name.asc(),"name_desc":InventoryItem.name.desc(),"stock":available.asc()}
    page=paginate(query.order_by(sorts.get(request.args.get("order"),InventoryItem.name.asc()),InventoryItem.id))
    return render_template("inventory.html",items=page.items,page=page)


@admin.post("/inventory")
@login_required
def add_supply():
    require("supplies")
    try:
        form = request.form
        raw = form.get("quantity_on_hand", "").strip()
        item = InventoryItem(name=text_field(form.get("name"), "an item name", 180),
                             sku=text_field(form.get("sku"), "SKU", 50, required=False).upper() or None,
                             unit=text_field(form.get("unit"), "a unit", 30),
                             quantity_on_hand=0 if raw == "0" else positive_integer(raw, "opening quantity"))
        db.session.add(item)
        db.session.flush()
        record("SUPPLY_ADDED", f"{item.name} #{item.id}, opening quantity {item.quantity_on_hand} {item.unit}")
        db.session.commit()
    except ValueError as exc:
        flash(str(exc), "error")
    except IntegrityError:
        db.session.rollback()
        flash("An item with that SKU already exists.", "error")
    else:
        flash("Supply item added.", "success")
    return redirect(url_for("admin.inventory"))


@admin.post("/inventory/<int:item_id>/receive")
@login_required
def receive_stock(item_id):
    require("supplies")
    item = db.get_or_404(InventoryItem, item_id, with_for_update=True)
    try:
        quantity = positive_integer(request.form.get("quantity"), "stock received")
        total = (item.quantity_on_hand or 0) + quantity
        if total > 2147483647:
            raise ValueError("Stock exceeds the supported quantity.")
        record("STOCK_RECEIVED", f"{item.name} #{item.id}: {item.quantity_on_hand} → {total}. Stock received.")
        item.quantity_on_hand = total
        db.session.commit()
        flash("Stock received.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("admin.inventory"))


@admin.route("/vehicles", methods=["GET", "POST"])
@login_required
def vehicles():
    require("fleet")
    if request.method == "GET":
        from app.models import MaintenanceWindow
        query=search(Vehicle.query,Vehicle.plate_number,Vehicle.vehicle_name,Vehicle.vehicle_type)
        if request.args.get("active") in ("1","0"):
            query=query.filter_by(is_active=request.args["active"]=="1")
        if request.args.get("seats",type=int):
            query=query.filter(Vehicle.capacity>=request.args.get("seats",type=int))
        sorts={"plate":Vehicle.plate_number.asc(),"name":Vehicle.vehicle_name.asc(),"capacity":Vehicle.capacity.desc()}
        page=paginate(query.order_by(sorts.get(request.args.get("order"),Vehicle.plate_number.asc()),Vehicle.id))
        windows=MaintenanceWindow.query.filter(MaintenanceWindow.end>=db.func.now()).order_by(MaintenanceWindow.start).all()
        return render_template("admin_vehicles.html", vehicles=page.items,page=page,windows=windows)
    try:
        form = request.form
        vehicle = Vehicle(vehicle_name=text_field(form.get("vehicle_name"), "a vehicle name", 120),
                          plate_number=text_field(form.get("plate_number"), "a plate number", 30).upper(),
                          vehicle_type=text_field(form.get("vehicle_type"), "a vehicle type", 80),
                          capacity=positive_integer(form.get("capacity"), "passenger seats"))
        db.session.add(vehicle)
        record("VEHICLE_ADDED", f"{vehicle.vehicle_name} · {vehicle.plate_number}")
        db.session.commit()
    except ValueError as exc:
        flash(str(exc), "error")
    except IntegrityError:
        db.session.rollback()
        flash("A vehicle with that plate number already exists.", "error")
    else:
        flash("Vehicle added.", "success")
    return redirect(url_for("admin.vehicles"))


@admin.post("/<any(inventory,vehicles):catalog>/<int:entry_id>/availability")
@login_required
def set_availability(catalog, entry_id):
    require("supplies" if catalog=="inventory" else "fleet")
    entry = db.get_or_404(InventoryItem if catalog == "inventory" else Vehicle, entry_id, with_for_update=True)
    value = request.form.get("active")
    if value not in ("0", "1"):
        abort(400)
    new_state = value == "1"
    record("AVAILABILITY_CHANGED", f"{catalog} #{entry_id}: {entry.is_active} → {new_state}. " + (request.form.get("reason") or "Changed from catalog")[:300])
    entry.is_active = new_state
    db.session.commit()
    flash("Availability updated.", "success")
    return redirect(url_for("admin." + catalog))


@admin.get("/reports/export")
@login_required
def export_report():
    require_admin()
    return send_file(export_requests(), as_attachment=True, download_name="requesthub_report.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
