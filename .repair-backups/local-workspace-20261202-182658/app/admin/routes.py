from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app.models import InventoryItem, Vehicle
from app.requests.validation import positive_integer, text_field
from app.services.reports import export_requests
from extensions import db

admin = Blueprint("admin", __name__)


def require_admin():
    if current_user.role not in ("admin", "super_admin"):
        abort(403)


@admin.get("/inventory")
@login_required
def inventory():
    if current_user.role not in ("admin", "super_admin", "staff"):
        abort(403)
    query = InventoryItem.query
    if current_user.role == "staff":
        query = query.filter_by(is_active=True)
    return render_template("inventory.html", items=query.order_by(InventoryItem.name, InventoryItem.id).all())


@admin.post("/inventory")
@login_required
def add_supply():
    require_admin()
    try:
        form = request.form
        raw = form.get("quantity_on_hand", "").strip()
        item = InventoryItem(name=text_field(form.get("name"), "an item name", 180),
                             sku=text_field(form.get("sku"), "SKU", 50, required=False).upper() or None,
                             unit=text_field(form.get("unit"), "a unit", 30),
                             quantity_on_hand=0 if raw == "0" else positive_integer(raw, "opening quantity"))
        db.session.add(item)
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
    require_admin()
    item = db.get_or_404(InventoryItem, item_id, with_for_update=True)
    try:
        quantity = positive_integer(request.form.get("quantity"), "stock received")
        total = (item.quantity_on_hand or 0) + quantity
        if total > 2147483647:
            raise ValueError("Stock exceeds the supported quantity.")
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
    require_admin()
    if request.method == "GET":
        return render_template("admin_vehicles.html", vehicles=Vehicle.query.order_by(Vehicle.plate_number).all())
    try:
        form = request.form
        vehicle = Vehicle(vehicle_name=text_field(form.get("vehicle_name"), "a vehicle name", 120),
                          plate_number=text_field(form.get("plate_number"), "a plate number", 30).upper(),
                          vehicle_type=text_field(form.get("vehicle_type"), "a vehicle type", 80),
                          capacity=positive_integer(form.get("capacity"), "passenger seats"))
        db.session.add(vehicle)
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
    require_admin()
    entry = db.get_or_404(InventoryItem if catalog == "inventory" else Vehicle, entry_id, with_for_update=True)
    value = request.form.get("active")
    if value not in ("0", "1"):
        abort(400)
    entry.is_active = value == "1"
    db.session.commit()
    flash("Availability updated.", "success")
    return redirect(url_for("admin." + catalog))


@admin.get("/reports/export")
@login_required
def export_report():
    require_admin()
    return send_file(export_requests(), as_attachment=True, download_name="requesthub_report.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
