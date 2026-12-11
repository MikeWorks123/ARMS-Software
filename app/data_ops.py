import csv
from io import BytesIO, StringIO
from unicodedata import normalize

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.inventory_units import resolve_unit, unit_choices
from app.models import Department, InventoryItem, ServiceRequest, User, Vehicle
from app.portal import amount, filtered_requests
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed, require
from app.services.catalog_listing import inventory_listing, users_listing, vehicles_listing
from app.services.events import record
from app.services.custom_fields import export_values, visible_columns
from app.services.reports import export_requests
from extensions import db

data_tools = Blueprint("data_tools", __name__)
MAX_BYTES = 256 * 1024
MAX_ROWS = 500
SCHEMAS = {
    "inventory": ("supplies", InventoryItem, "sku", ("sku", "name", "unit", "quantity_on_hand", "reorder_level", "unit_cost", "additional_details")),
    "vehicles": ("fleet", Vehicle, "plate_number", ("plate_number", "vehicle_name", "vehicle_type", "capacity")),
    "users": ("admin", User, "email", ("email", "name", "employee_no", "department")),
}


def nonnegative(value, label):
    return 0 if value == "0" else positive_integer(value, label)


def prepare_record(kind, row, departments, units):
    if kind == "inventory":
        return dict(
            sku=text_field(row["sku"], "SKU", 50).upper(),
            name=text_field(row["name"], "an item name", 180),
            unit=resolve_unit(row["unit"], choices=units),
            additional_details=text_field(row.get("additional_details"), "additional details", 1000, required=False) or None,
            quantity_on_hand=nonnegative(row["quantity_on_hand"].strip(), "opening stock"),
            reorder_level=nonnegative(row["reorder_level"].strip(), "reorder level"),
            unit_cost=amount(row["unit_cost"]),
        )
    if kind == "vehicles":
        return dict(
            plate_number=text_field(row["plate_number"], "a plate number", 30).upper(),
            vehicle_name=text_field(row["vehicle_name"], "a vehicle name", 120),
            vehicle_type=text_field(row["vehicle_type"], "a vehicle type", 80),
            capacity=positive_integer(row["capacity"].strip(), "passenger seats"),
        )
    email = text_field(row["email"], "an email address", 180).lower()
    local, _, domain = email.rpartition("@")
    if not local or "@" in local or "." not in domain or any(c.isspace() for c in email):
        raise ValueError("Enter a valid email address.")
    department = text_field(row["department"], "department", 120, required=False)
    if department and department not in departments:
        raise ValueError("Department must match an existing department name.")
    return dict(email=email, name=text_field(row["name"], "a name", 150),
                employee_no=text_field(row["employee_no"], "employee number", 50, required=False) or None,
                department_id=departments.get(department), role="requester", is_active=False)


def parse_import(kind, data):
    _, model, key, fields = SCHEMAS[kind]
    reader = csv.DictReader(StringIO(data, newline=""), strict=True)
    headers = reader.fieldnames or []
    provided = set(headers)
    expected = set(fields)
    legacy_inventory = kind == "inventory" and provided == expected - {"additional_details"}
    if len(headers) != len(provided) or (provided != expected and not legacy_inventory):
        raise ValueError("Use the exact column headers in the downloadable template.")
    units = unit_choices() if kind == "inventory" else []
    departments = {d.name: d.id for d in Department.query.all()} if kind == "users" else {}
    column = getattr(model, key)
    existing = {v for v, in db.session.query(func.lower(column)).filter(column.is_not(None))}
    employee_numbers = {number for number, in db.session.query(User.employee_no).filter(User.employee_no.is_not(None))} if kind == "users" else set()
    records, errors = [], []
    for index, row in enumerate(reader, start=1):
        if index > MAX_ROWS:
            raise ValueError(f"Import no more than {MAX_ROWS} rows at once.")
        try:
            if None in row or any(v is None for v in row.values()):
                raise ValueError("Column count does not match the header.")
            prepared = prepare_record(kind, row, departments, units)
            normalized = prepared[key].lower()
            if normalized in existing:
                raise ValueError(f"Duplicate {key.replace('_', ' ')}.")
            employee_number = prepared.get("employee_no")
            if employee_number and employee_number in employee_numbers:
                raise ValueError("Duplicate employee number.")
            existing.add(normalized)
            if employee_number:
                employee_numbers.add(employee_number)
            records.append(prepared)
        except ValueError as exc:
            errors.append(f"Line {reader.line_num}: {exc}")
    if not records and not errors:
        raise ValueError("Add at least one row below the header.")
    return records, errors


@data_tools.get("/data/template/<kind>")
@login_required
def template(kind):
    if kind not in SCHEMAS:
        abort(404)
    area, _, _, fields = SCHEMAS[kind]
    require(area)
    output = StringIO(newline="")
    csv.writer(output).writerow(fields)
    return send_file(BytesIO(output.getvalue().encode("utf-8-sig")), as_attachment=True,
                     download_name=f"requesthub-{kind}-template.csv", mimetype="text/csv")


def preview_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="requesthub-csv-import")


def csv_input():
    source = request.files.get("file")
    if source is None or not source.filename:
        raise ValueError("Choose a UTF-8 CSV file.")
    raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("CSV must be 256 KB or smaller.")
    return raw.decode("utf-8-sig")


@data_tools.route("/data/import", methods=["GET", "POST"])
@login_required
def imports():
    choices = [name for name, definition in SCHEMAS.items() if allowed(definition[0])]
    if not choices:
        abort(403)
    kind = request.form.get("kind") or request.args.get("kind") or choices[0]
    if kind not in choices:
        abort(403)
    rows, errors, token = [], [], None
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "preview":
                data = csv_input()
            elif action == "commit":
                receipt = preview_signer().loads(request.form.get("preview_token", ""), max_age=900)
                if receipt["kind"] != kind or receipt["actor"] != current_user.get_id():
                    raise ValueError("Preview the file again before importing.")
                data = receipt["data"]
            else:
                abort(400)
            rows, errors = parse_import(kind, data)
            if rows and not errors:
                if action == "commit":
                    model = SCHEMAS[kind][1]
                    db.session.add_all(model(**row) for row in rows)
                    record("CSV_IMPORT", f"Added {len(rows)} records to {kind}.")
                    db.session.commit()
                    flash(f"Imported {len(rows)} {kind} records.", "success")
                    return redirect(url_for("data_tools.imports", kind=kind), code=303)
                token = preview_signer().dumps({"kind": kind, "actor": current_user.get_id(), "data": data})
        except IntegrityError:
            db.session.rollback()
            errors.append("Records changed after preview. Check for duplicates and preview again.")
        except BadData:
            errors.append("This preview expired or changed. Preview the file again before importing.")
        except (csv.Error, UnicodeError):
            errors.append("Use a well-formed UTF-8 CSV.")
        except ValueError as exc:
            errors.append(str(exc))
    return render_template("data_import.html", choices=choices, kind=kind, rows=rows, token=token, errors=errors)


def safe_csv_cell(value):
    if isinstance(value, str):
        normalized = normalize("NFKC", value).lstrip()
        if value.startswith(("\t", "\r", "\n")) or normalized.startswith(("=", "+", "-", "@")):
            return "'" + value
    return value


def export_file(output, filename, mimetype):
    response = send_file(output, as_attachment=True, download_name=filename, mimetype=mimetype)
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


@data_tools.get("/data/export/<any(inventory,vehicles,users):kind>")
@login_required
def catalog_export(kind):
    if kind == "inventory":
        query = inventory_listing()
        fields = (
            "sku", "name", "unit", "quantity_on_hand", "reserved_quantity", "available_quantity",
            "reorder_level", "unit_cost", "active", "additional_details",
        )
        rows = (
            (item, (item.sku, item.name, item.unit, item.quantity_on_hand or 0, item.reserved_quantity,
             item.available_quantity, item.reorder_level, item.unit_cost, "Yes" if item.is_active else "No", item.additional_details))
            for item in query.yield_per(200)
        )
    elif kind == "vehicles":
        query = vehicles_listing()
        fields = ("plate_number", "vehicle_name", "vehicle_type", "capacity", "active")
        rows = (
            (vehicle, (vehicle.plate_number, vehicle.vehicle_name, vehicle.vehicle_type, vehicle.capacity,
             "Yes" if vehicle.is_active else "No"))
            for vehicle in query.yield_per(200)
        )
    else:
        query = users_listing().options(joinedload(User.department))
        fields = ("email", "name", "employee_no", "department", "role", "duty", "active")
        rows = (
            (user, (user.email, user.name, user.employee_no, user.department.name if user.department else None,
             user.role, user.duty, "Yes" if user.is_active else "No"))
            for user in query.yield_per(200)
        )
    output = StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    columns = visible_columns(kind)
    writer.writerow([safe_csv_cell(value) for value in (*fields, *(column.label for column in columns))])
    writer.writerows(tuple(safe_csv_cell(value) for value in row) for row in export_values(kind, rows, columns))
    return export_file(BytesIO(output.getvalue().encode("utf-8-sig")), f"requesthub-{kind}.csv", "text/csv")


@data_tools.get("/data/export/requests")
@login_required
def filtered_export():
    order = ServiceRequest.created_at.asc() if request.args.get("order") == "oldest" else ServiceRequest.created_at.desc()
    return export_file(
        export_requests(filtered_requests().order_by(order, ServiceRequest.id.desc()), visible_columns('requests')),
        "requesthub-filtered-requests.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
