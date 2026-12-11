from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.employee_models import Employee
from app.inventory_units import resolve_unit, unit_choices
from app.models import InventoryItem, Vehicle
from app.requests.validation import positive_integer, text_field
from app.services.events import record
from app.services.access import require
from app.services.catalog_listing import inventory_listing, vehicles_listing
from app.services.listing import paginate, search
from app.services.custom_fields import definitions, filter_records, form_values, save_values
from app.services.reports import export_requests
from app.services.stock_service import change_stock
from extensions import db

admin = Blueprint("admin", __name__)


def require_admin():
    if current_user.role not in ("admin", "super_admin"):
        abort(403)


@admin.get("/employees")
@login_required
def employees():
    require_admin()
    supervisor = aliased(Employee)
    query = Employee.query.add_columns(supervisor.full_name).outerjoin(
        supervisor, Employee.supervisor_employee_id == supervisor.employee_id,
    )
    query = search(query, Employee.employee_id, Employee.full_name, Employee.work_email, Employee.job_title)

    department = request.args.get("department")
    status = request.args.get("status")
    if department:
        query = query.filter(Employee.department == department)
    if status:
        query = query.filter(Employee.employment_status == status)

    departments = db.session.query(Employee.department).filter(
        Employee.department.is_not(None), Employee.department != "",
    ).distinct().order_by(Employee.department).all()
    statuses = db.session.query(Employee.employment_status).distinct().order_by(Employee.employment_status).all()
    query = filter_records('employees', query)
    page = paginate(query.order_by(func.lower(Employee.full_name), Employee.employee_id))
    return render_template("employees.html", page=page, departments=[(value, value) for value, in departments],
                           statuses=[(value, value) for value, in statuses])


@admin.get("/inventory")
@login_required
def inventory():
    page = paginate(inventory_listing())
    return render_template("inventory.html", items=page.items, page=page)


@admin.post("/inventory", endpoint="legacy_add_supply")
@admin.route("/inventory/new", methods=("GET", "POST"))
@login_required
def add_supply():
    require("supplies")
    units = unit_choices()
    selected_unit = "pcs" if request.method == "GET" else ""
    if request.method == "POST":
        try:
            form = request.form
            selected_unit = resolve_unit(form.get("unit"), choices=units)
            raw = form.get("quantity_on_hand", "").strip()
            item = InventoryItem(name=text_field(form.get("name"), "an item name", 180),
                                 sku=text_field(form.get("sku"), "SKU", 50, required=False).upper() or None,
                                 unit=selected_unit,
                                 additional_details=text_field(form.get("additional_details"), "additional details", 1000, required=False) or None,
                                 quantity_on_hand=0 if raw == "0" else positive_integer(raw, "opening quantity"))
            values = form_values("inventory", form)
            db.session.add(item)
            db.session.flush()
            save_values("inventory", item, values)
            record("SUPPLY_ADDED", f"{item.name} #{item.id}, opening quantity {item.quantity_on_hand} {item.unit}")
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        except IntegrityError:
            db.session.rollback()
            flash("An item with that SKU already exists.", "error")
        else:
            flash("Supply item added.", "success")
            return redirect(url_for("admin.inventory"))
    return render_template("inventory_add.html", columns=definitions("inventory"), units=units,
                           selected_unit=selected_unit), (400 if request.method == "POST" else 200)


@admin.post("/inventory/<int:item_id>/receive")
@login_required
def receive_stock(item_id):
    require("supplies")
    item = db.get_or_404(InventoryItem, item_id, with_for_update=True)
    try:
        quantity = positive_integer(request.form.get("quantity"), "stock received")
        change_stock(item, kind="Manual receipt", reason="Stock received.", on_hand_delta=quantity)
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
        page = paginate(vehicles_listing())
        windows=MaintenanceWindow.query.filter(MaintenanceWindow.end>=db.func.now()).order_by(MaintenanceWindow.start).all()
        return render_template("admin_vehicles.html", vehicles=page.items,page=page,windows=windows)
    try:
        form = request.form
        vehicle = Vehicle(vehicle_name=text_field(form.get("vehicle_name"), "a vehicle name", 120),
                          plate_number=text_field(form.get("plate_number"), "a plate number", 30).upper(),
                          vehicle_type=text_field(form.get("vehicle_type"), "a vehicle type", 80),
                          capacity=positive_integer(form.get("capacity"), "passenger seats"))
        db.session.add(vehicle)
        db.session.flush()
        save_values('vehicles', vehicle, form_values('vehicles', form))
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
