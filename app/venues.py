import base64
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, abort, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError

from app.inventory_units import resolve_unit, unit_choices
from app.models import InventoryItem, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import allowed, require
from app.services.events import record
from app.services.fleet_dashboard import MANILA
from app.services.listing import paginate, search
from app.venue_models import Venue, VenueBlackout, VenueResource, VenueSpace, VenueSuggestion
from extensions import db


venues = Blueprint("venues", __name__, url_prefix="/venues")
KINDS = ("Internal", "External")
PAYMENT_METHODS = ("Not applicable", "Bank transfer", "Check", "Cash", "E-wallet", "Other")


def _name_key(name):
    value = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    if not value or len(value) > 480:
        raise ValueError("Enter a valid name.")
    return value


def _choice(value, options, label):
    if value not in options:
        raise ValueError(f"Choose a valid {label}.")
    return value


def _amount(raw, label):
    try:
        value = Decimal(raw or "0")
        if not value.is_finite() or not 0 <= value < 10**12 or value != value.quantize(Decimal("0.01")):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Enter a nonnegative {label} with at most two decimal places.") from None
    return value


def _minutes(raw, label):
    value = 0 if raw in ("", None, "0") else positive_integer(raw, label)
    if value > 1440:
        raise ValueError(f"{label.capitalize()} cannot exceed 1,440 minutes.")
    return value


def _hours(form):
    raw_open, raw_close = form.get("opens_at"), form.get("closes_at")
    if not raw_open and not raw_close:
        return None, None
    try:
        if not raw_open or not raw_close or not all(re.fullmatch(r"\d{2}:\d{2}", value) for value in (raw_open, raw_close)):
            raise ValueError
        opening, closing = time.fromisoformat(raw_open), time.fromisoformat(raw_close)
        if opening >= closing:
            raise ValueError
    except ValueError:
        raise ValueError("Enter both booking hours with closing later than opening, or leave both blank.") from None
    return opening, closing


def _optional(fields, form):
    return {
        key: text_field(form.get(key), label, limit, required=False) or None
        for key, label, limit in fields
    }


def _payment_cipher():
    configured = current_app.config.get("VENUE_PAYMENT_KEY")
    if configured:
        try:
            return Fernet(configured.encode() if isinstance(configured, str) else configured)
        except ValueError:
            raise ValueError("The venue payment key is invalid. Contact the administrator.") from None
    secret = current_app.secret_key
    if not secret:
        raise ValueError("Venue payment details require a configured application secret.")
    if isinstance(secret, str):
        secret = secret.encode()
    digest = hashlib.sha256(b"RequestHub venue payment account v1\0" + secret).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _payment_account(venue, form):
    name = text_field(form.get("account_name"), "account name", 180, required=False)
    number = text_field(form.get("account_number"), "account number", 80, required=False)
    clear = form.get("clear_account") == "on"
    if clear and (name or number):
        raise ValueError("Clear the current payment account or enter its replacement.")
    if clear:
        venue.payment_account = None
    elif name or number:
        if number and not re.fullmatch(r"[A-Za-z0-9 .:/+()-]{2,80}", number):
            raise ValueError("Enter a valid account number using only letters, numbers, or common separators.")
        cipher = _payment_cipher()
        if venue.payment_account and (not name or not number):
            try:
                prior = json.loads(cipher.decrypt(venue.payment_account).decode())
            except (InvalidToken, ValueError, UnicodeError):
                raise ValueError("The saved account cannot be read. Enter both fields to replace it or clear it.") from None
            name = name or prior.get("name", "")
            number = number or prior.get("number", "")
        venue.payment_account = cipher.encrypt(json.dumps({"name": name, "number": number}).encode())


def _venue_fields(venue, form):
    name = text_field(form.get("name"), "venue name", 180)
    venue.name = name
    venue.name_key = _name_key(name)
    venue.address = text_field(form.get("address"), "location or address", 500)
    venue.kind = _choice(form.get("kind"), KINDS, "venue type")
    venue.capacity = positive_integer(form.get("capacity"), "maximum capacity")
    if any(space.capacity > venue.capacity for space in venue.spaces if space.active):
        raise ValueError("Maximum capacity cannot be below an active room's capacity.")
    venue.setup_minutes = _minutes(form.get("setup_minutes"), "setup time")
    venue.teardown_minutes = _minutes(form.get("teardown_minutes"), "teardown time")
    venue.opens_at, venue.closes_at = _hours(form)
    venue.payment_method = _choice(form.get("payment_method"), PAYMENT_METHODS, "payment method")
    venue.rental_fee = _amount(form.get("rental_fee"), "rental fee")
    venue.deposit = _amount(form.get("deposit"), "deposit")
    details = _optional((
        ("map_url", "map link", 500), ("accessibility", "accessibility details", 500),
        ("parking_and_loading", "parking and loading details", 500),
        ("contact_name", "contact name", 150), ("contact_email", "contact email", 180),
        ("contact_phone", "contact phone", 60), ("payment_terms", "payment terms", 500),
        ("balance_terms", "balance terms", 500), ("cancellation_terms", "cancellation terms", 500),
    ), form)
    if details["map_url"]:
        try:
            url = urlsplit(details["map_url"])
            if (url.scheme not in ("https", "http") or not url.hostname or url.username or url.password
                    or "\\" in details["map_url"] or any(char.isspace() for char in details["map_url"])):
                raise ValueError
        except ValueError:
            raise ValueError("Enter a valid HTTP or HTTPS map link.") from None
    if details["contact_email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", details["contact_email"]):
        raise ValueError("Enter a valid contact email address.")
    for field, value in details.items():
        setattr(venue, field, value)
    _payment_account(venue, form)


def _maybe_venue(venue_id, lock=False):
    query = Venue.query.filter_by(id=venue_id)
    if not allowed("admin"):
        query = query.filter_by(active=True)
    if lock:
        query = query.with_for_update()
    return query.first_or_404()


def _suggestion_for(suggestion_id, lock=False):
    query = VenueSuggestion.query.filter_by(id=suggestion_id)
    if lock:
        query = query.with_for_update()
    row = query.first_or_404()
    if row.status != "Submitted":
        raise ValueError("This venue suggestion has already been reviewed.")
    return row


@venues.get("/")
@login_required
def index():
    admin = allowed("admin")
    query = search(Venue.query, Venue.name, Venue.address, key="q")
    kind = request.args.get("kind")
    if kind in KINDS:
        query = query.filter_by(kind=kind)
    if not admin:
        query = query.filter_by(active=True)
    elif request.args.get("active") in ("1", "0"):
        query = query.filter_by(active=request.args["active"] == "1")
    page = paginate(query.order_by(Venue.name_key, Venue.id))
    return render_template("venue_directory.html", page=page, can_manage=admin, kinds=KINDS)


@venues.get("/<int:venue_id>")
@login_required
def detail(venue_id):
    venue = _maybe_venue(venue_id)
    blackouts = [entry for entry in venue.blackouts if _local(entry.ends_at).date() >= utcnow().astimezone(MANILA).date()]
    return render_template("venue_detail.html", venue=venue, blackouts=blackouts,
                           can_manage=allowed("admin"), can_view_finance=allowed("finance"))


@venues.route("/<int:venue_id>/payment", methods=["GET", "POST"])
@login_required
def payment(venue_id):
    require("finance")
    venue = _maybe_venue(venue_id)
    account = None
    if request.method == "POST" and venue.payment_account:
        try:
            account = json.loads(_payment_cipher().decrypt(venue.payment_account).decode())
        except (InvalidToken, ValueError, UnicodeError):
            flash("Payment account details cannot be read using the configured key.", "error")
        else:
            record("VENUE_ACCOUNT_VIEWED", f"Viewed the payment account for venue #{venue.id}.")
            db.session.commit()
    response = make_response(render_template("venue_payment.html", venue=venue, account=account, can_manage=allowed("admin")))
    response.headers["Cache-Control"] = "no-store"
    return response


def _form_context(venue, submitted=None, suggestion=None):
    items = []
    if venue is not None:
        saved_ids = [row.inventory_id for row in venue.resources if row.inventory_id is not None]
        items = InventoryItem.query.filter(or_(InventoryItem.is_active.is_(True),
                                               InventoryItem.id.in_(saved_ids))).order_by(InventoryItem.name).all()
    return render_template("venue_form.html", venue=venue, submitted=submitted, suggestion=suggestion,
                           kinds=KINDS, methods=PAYMENT_METHODS, items=items, units=unit_choices(),
                           can_manage=True)


@venues.route("/new", methods=["GET", "POST"])
@login_required
def create():
    require("admin")
    source_id = request.args.get("suggestion", type=int)
    suggestion = None
    venue = Venue()
    try:
        if source_id is not None:
            suggestion = _suggestion_for(source_id, lock=request.method == "POST")
        if request.method == "POST":
            _venue_fields(venue, request.form)
            db.session.add(venue)
            db.session.flush()
            record("VENUE_REGISTERED", f"Registered venue #{venue.id}.")
            if suggestion:
                _decide_suggestion(suggestion, "Registered", "Registered as a new venue.", venue)
            db.session.commit()
            flash("Venue registered. Add rooms, provided items, or blackout dates if needed.", "success")
            return redirect(url_for("venues.edit", venue_id=venue.id))
    except (ValueError, IntegrityError) as error:
        db.session.rollback()
        flash(_save_error(error), "error")
        if request.method == "POST":
            return _form_context(None, request.form, suggestion), 400
        return redirect(url_for("venues.suggestions"))
    return _form_context(None, suggestion=suggestion)


def _save_error(error):
    return str(error) if isinstance(error, ValueError) else "A venue or room with the same name already exists."


@venues.route("/<int:venue_id>/edit", methods=["GET", "POST"])
@login_required
def edit(venue_id):
    require("admin")
    venue = _maybe_venue(venue_id, lock=request.method == "POST")
    if request.method == "POST":
        try:
            _venue_fields(venue, request.form)
            record("VENUE_UPDATED", f"Updated venue #{venue.id}.")
            db.session.commit()
            flash("Venue details saved.", "success")
            return redirect(url_for("venues.edit", venue_id=venue.id))
        except (ValueError, IntegrityError) as error:
            db.session.rollback()
            flash(_save_error(error), "error")
            return _form_context(venue, request.form), 400
    return _form_context(venue)


def _record_id(raw, label):
    return positive_integer(raw, label) if raw else None


def _related(model, venue, row_id, label):
    if row_id:
        row = model.query.filter_by(id=row_id, venue_id=venue.id).first()
        if row is None:
            raise ValueError(f"Choose a {label} from this venue.")
        return row
    return None


def _room(venue, form):
    room_id = _record_id(form.get("row_id"), "room")
    room = _related(VenueSpace, venue, room_id, "room") or VenueSpace(venue=venue)
    name = text_field(form.get("name"), "room name", 180)
    capacity = positive_integer(form.get("capacity"), "room capacity")
    if capacity > venue.capacity:
        raise ValueError("Room capacity cannot exceed the venue's maximum capacity.")
    room.name, room.name_key, room.capacity = name, _name_key(name), capacity
    room.layout = text_field(form.get("layout"), "seating layout", 500, required=False) or None
    room.active = form.get("active") == "on"
    db.session.add(room)


def _resource(venue, form):
    resource_id = _record_id(form.get("row_id"), "item")
    current = _related(VenueResource, venue, resource_id, "venue item")
    space_id = _record_id(form.get("space_id"), "room")
    space = _related(VenueSpace, venue, space_id, "room")
    inventory_id = _record_id(form.get("inventory_id"), "inventory item")
    inventory = db.session.get(InventoryItem, inventory_id) if inventory_id else None
    same_item = current is not None and current.inventory_id == inventory_id
    if inventory_id and (inventory is None or (not inventory.is_active and not same_item)):
        raise ValueError("Choose an active Admin Inventory item.")
    previous_unit = current.unit if current else None
    unit = (inventory.unit or "pcs") if inventory else resolve_unit(form.get("unit"), current=previous_unit)
    row = current or VenueResource(venue=venue)
    row.space, row.inventory_item, row.unit = space, inventory, unit
    row.name = text_field(form.get("name"), "venue item name", 180)
    row.quantity = positive_integer(form.get("quantity"), "available quantity")
    row.included = form.get("included") == "on"
    row.requires_confirmation = form.get("requires_confirmation") == "on"
    row.extra_fee = Decimal("0") if row.included else _amount(form.get("extra_fee"), "per-unit charge")
    row.active = form.get("active") == "on"
    db.session.add(row)


def _local(value):
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(MANILA)


def _parse_local(raw):
    try:
        if not raw or "T" not in raw:
            raise ValueError
        value = datetime.fromisoformat(raw)
        if value.tzinfo is not None or not 2000 <= value.year <= 9998:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("Enter valid Manila dates and times for the blackout.") from None
    return value.replace(tzinfo=MANILA).astimezone(timezone.utc)


def _blackout(venue, form):
    start = _parse_local(form.get("starts_at"))
    end = _parse_local(form.get("ends_at"))
    if end <= start or start < utcnow():
        raise ValueError("A blackout must start in the future and end after its start.")
    room_id = _record_id(form.get("space_id"), "room")
    room = _related(VenueSpace, venue, room_id, "room")
    reason = text_field(form.get("reason"), "a blackout reason", 500)
    from app.event_models import ManagedEvent
    booking = ManagedEvent.query.filter(
        ManagedEvent.status == "Approved",
        or_(ManagedEvent.venue_id == venue.id,
            and_(ManagedEvent.venue_id.is_(None), ManagedEvent.venue_key == venue.name_key)),
        ManagedEvent.blocking_starts_at < end, ManagedEvent.blocking_ends_at > start,
    )
    if room is not None:
        booking = booking.filter(or_(ManagedEvent.venue_space_id.is_(None), ManagedEvent.venue_space_id == room.id))
    if db.session.scalar(db.select(booking.exists())):
        raise ValueError("An approved event overlaps this blackout. Choose another window or reschedule the event first.")
    db.session.add(VenueBlackout(venue=venue, space=room, starts_at=start, ends_at=end, reason=reason))


@venues.post("/<int:venue_id>/manage")
@login_required
def manage(venue_id):
    require("admin")
    venue = _maybe_venue(venue_id, lock=True)
    action = request.form.get("action")
    try:
        if action == "room":
            _room(venue, request.form)
            key, message, anchor = "VENUE_ROOM_UPDATED", "Room saved.", "venue-rooms"
        elif action == "resource":
            _resource(venue, request.form)
            key, message, anchor = "VENUE_RESOURCE_UPDATED", "Venue item saved.", "venue-items"
        elif action == "blackout":
            _blackout(venue, request.form)
            key, message, anchor = "VENUE_BLACKOUT_ADDED", "Blackout added.", "venue-blackouts"
        elif action == "remove_blackout":
            row_id = positive_integer(request.form.get("row_id"), "blackout")
            db.session.delete(_related(VenueBlackout, venue, row_id, "blackout"))
            key, message, anchor = "VENUE_BLACKOUT_REMOVED", "Blackout removed.", "venue-blackouts"
        elif action == "status":
            active = _choice(request.form.get("active"), ("1", "0"), "venue status")
            venue.active = active == "1"
            key, message, anchor = "VENUE_STATUS_UPDATED", "Venue activated." if venue.active else "Venue deactivated.", "venue-settings"
        else:
            abort(404)
        record(key, f"{message} Venue #{venue.id}.")
        db.session.commit()
        flash(message, "success")
    except (ValueError, IntegrityError) as error:
        db.session.rollback()
        flash(_save_error(error), "error")
        anchor = {"room": "venue-rooms", "resource": "venue-items",
                  "blackout": "venue-blackouts", "remove_blackout": "venue-blackouts"}.get(action, "venue-settings")
    return redirect(url_for("venues.edit", venue_id=venue_id) + "#" + anchor)


@venues.route("/suggest", methods=["GET", "POST"])
@login_required
def suggest():
    if request.method == "POST":
        try:
            row = VenueSuggestion(
                requester_id=current_user.id, name=text_field(request.form.get("name"), "venue name", 180),
                address=text_field(request.form.get("address"), "location or address", 500),
                kind=_choice(request.form.get("kind"), KINDS, "venue type"),
                note=text_field(request.form.get("note"), "suggestion notes", 1000, required=False),
            )
            db.session.add(row)
            db.session.flush()
            record("VENUE_SUGGESTED", f"Submitted venue suggestion #{row.id}.")
            db.session.commit()
            flash("Venue suggestion submitted for Admin review.", "success")
            return redirect(url_for("venues.suggest"))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
    own = VenueSuggestion.query.filter_by(requester_id=current_user.id).order_by(VenueSuggestion.id.desc())
    return render_template("venue_suggest.html", page=paginate(own), kinds=KINDS, can_manage=allowed("admin"))


@venues.get("/suggestions")
@login_required
def suggestions():
    require("admin")
    status = request.args.get("status")
    query = search(VenueSuggestion.query, VenueSuggestion.name, VenueSuggestion.address, key="q")
    if status in ("Submitted", "Registered", "Declined"):
        query = query.filter_by(status=status)
    existing = Venue.query.filter_by(active=True).order_by(Venue.name_key).all()
    return render_template("venue_suggestions.html", page=paginate(query.order_by(VenueSuggestion.id.desc())),
                           existing=existing, can_manage=True)


def _decide_suggestion(row, status, note, venue=None):
    row.status = status
    row.decision_note = note
    row.venue = venue
    row.reviewed_by_id = current_user.id
    row.reviewed_at = utcnow()
    record("VENUE_SUGGESTION_REVIEWED", f"{status} venue suggestion #{row.id}.")


@venues.post("/suggestions/<int:suggestion_id>")
@login_required
def review_suggestion(suggestion_id):
    require("admin")
    try:
        row = _suggestion_for(suggestion_id, lock=True)
        action = _choice(request.form.get("action"), ("link", "decline"), "review action")
        note = text_field(request.form.get("note"), "a decision note", 500, required=action == "decline")
        if action == "link":
            venue_id = positive_integer(request.form.get("venue_id"), "registered venue")
            venue = Venue.query.filter_by(id=venue_id, active=True).first()
            if venue is None:
                raise ValueError("Select an active registered venue.")
            _decide_suggestion(row, "Registered", note or "Linked to an existing venue.", venue)
        else:
            _decide_suggestion(row, "Declined", note)
        db.session.commit()
        flash("Venue suggestion reviewed.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    return redirect(url_for("venues.suggestions"))
