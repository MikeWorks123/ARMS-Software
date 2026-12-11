from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.requests.validation import text_field
from app.services.access import require
from app.services.events import record
from app.stock_models import PurchaseLine, PurchaseOrder
from extensions import db

inventory_units = Blueprint("inventory_units", __name__)

DEFAULT_UNITS = (
    ("pcs", "Pc/s"), ("box", "Box/es"), ("packs", "Pack/s"), ("roll", "Roll/s"),
    ("unit", "Unit/s"), ("user", "User/s"), ("gal", "Gal/s"), ("ltr", "Ltr/s"),
    ("pail", "Pail/s"), ("bundle", "Bundle/s"), ("meter", "Meter/s"), ("ream", "Ream/s"),
    ("yard", "Yard/s"), ("lot", "Lot/s"),
)
BUILTIN_ALIASES = {
    "pcs": ("pc", "piece", "pieces"),
    "box": ("boxes",),
    "packs": ("pack",),
    "roll": ("rolls",),
    "unit": ("units",),
    "user": ("users",),
    "gal": ("gals", "gallon", "gallons"),
    "ltr": ("ltrs", "liter", "liters", "litre", "litres", "l"),
    "pail": ("pails",),
    "bundle": ("bundles",),
    "meter": ("meters", "metre", "metres", "m"),
    "ream": ("reams",),
    "yard": ("yards", "yd", "yds"),
    "lot": ("lots",),
}
UNIT_CODES = {
    spelling.casefold(): code
    for code, label in DEFAULT_UNITS
    for spelling in (code, label, *BUILTIN_ALIASES[code])
}


class InventoryUnit(db.Model):
    __tablename__ = "inventory_units"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), nullable=False, unique=True)
    label = db.Column(db.String(60), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, server_default=db.true())


def builtin_code(value):
    return UNIT_CODES.get((value or "").strip().casefold())


def unit_identity(value):
    unit = value or "pcs"
    return builtin_code(unit) or unit.strip().casefold()


def equivalent_units(left, right):
    return unit_identity(left) == unit_identity(right)


def unit_records():
    # Default choices are present even in test databases created with create_all.
    configured = {entry.code: (entry.label, entry.is_active) for entry in InventoryUnit.query.all()}
    records = {code: configured.pop(code, (label, True)) for code, label in DEFAULT_UNITS}
    records.update(sorted(configured.items(), key=lambda entry: entry[1][0].casefold()))
    return records


def unit_choices(current=None):
    choices = [(code, label) for code, (label, active) in unit_records().items() if active]
    if current and not any(code == current for code, _ in choices):
        # Keep the exact stored token for old or inactive values.
        choices.append((current, f"{current} (current unit)"))
    return choices


def resolve_unit(value, current=None, choices=None):
    text = text_field(value, "a unit", 60)
    if current and equivalent_units(text, current):
        return current
    options = unit_choices() if choices is None else choices
    matching_code = builtin_code(text)
    for code, label in options:
        if matching_code == code or text.casefold() in (code.strip().casefold(), label.strip().casefold()):
            return code
    raise ValueError("Choose an active inventory unit.")


def change_inventory_unit(item, value):
    unit = resolve_unit(value, current=item.unit)
    if equivalent_units(item.unit, unit):
        return unit
    if item.quantity_on_hand or item.reserved_quantity:
        raise ValueError("Bring on-hand stock and reservations to zero before changing the unit.")
    from app.event_stock_models import EventInventoryLine
    on_loan = EventInventoryLine.query.filter(
        EventInventoryLine.inventory_id == item.id,
        EventInventoryLine.active.is_(True),
        EventInventoryLine.reusable.is_(True),
        EventInventoryLine.issued > EventInventoryLine.returned + EventInventoryLine.written_off,
    ).first()
    if on_loan:
        raise ValueError("Record returns or write-offs for outstanding event stock before changing the unit.")
    open_line = PurchaseLine.query.join(PurchaseOrder).filter(
        PurchaseLine.inventory_id == item.id,
        PurchaseOrder.status.in_(("Ordered", "Partially received")),
        PurchaseLine.received < PurchaseLine.quantity,
    ).first()
    if open_line:
        raise ValueError("Receive or close outstanding purchase quantities before changing the unit.")
    return unit


@inventory_units.route("/admin/inventory/units", methods=["GET", "POST"])
@login_required
def manage():
    require("supplies")
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "create":
                label = text_field(request.form.get("label"), "a unit name", 30)
                exists = InventoryUnit.query.filter(
                    db.or_(func.lower(InventoryUnit.label) == label.lower(),
                           func.lower(InventoryUnit.code) == label.lower())
                ).first()
                if exists or builtin_code(label):
                    raise ValueError("This unit is already listed.")
                code = text_field(label.casefold(), "a unit code", 30)
                db.session.add(InventoryUnit(code=code, label=label, is_active=True))
                record("INVENTORY_UNIT_ADDED", f"Added unit {label}.")
                message = "Unit added."
            elif action == "status":
                code = request.form.get("code")
                text_field(code, "a unit", 30)
                value = request.form.get("active")
                if value not in ("0", "1"):
                    raise ValueError("Choose an availability status.")
                unit = InventoryUnit.query.filter_by(code=code).with_for_update().one_or_none()
                if not unit:
                    label = dict(DEFAULT_UNITS).get(code)
                    if not label:
                        raise ValueError("This unit is not listed.")
                    unit = InventoryUnit(code=code, label=label)
                    db.session.add(unit)
                unit.is_active = value == "1"
                record("INVENTORY_UNIT_STATUS", f"{unit.label}: {'active' if unit.is_active else 'inactive'}.")
                message = "Unit status updated."
            else:
                raise ValueError("Choose a unit action.")
            db.session.commit()
            flash(message, "success")
        except IntegrityError:
            db.session.rollback()
            flash("This unit is already listed.", "error")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        return redirect(url_for("inventory_units.manage"), code=303)
    return render_template("inventory_units.html", records=unit_records())
