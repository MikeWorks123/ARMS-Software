from datetime import datetime, timedelta
from unicodedata import normalize

from sqlalchemy import func, or_, select

from app.event_models import EventVenueNeed, ManagedEvent
from app.inventory_units import equivalent_units
from app.models import InventoryItem, utcnow
from app.requests.validation import positive_integer, text_field
from app.venue_models import Venue, VenueBlackout, VenueSpace
from extensions import db


def venue_key(name):
    return " ".join(normalize("NFKC", name).casefold().split())


def selected_venue(form):
    venue_id = positive_integer(form.get("venue_id"), "registered venue")
    venue = db.session.get(Venue, venue_id)
    if not venue or not venue.active:
        raise ValueError("Choose an active venue from the Venue Directory.")
    raw_space = form.get("venue_space_id")
    space_id = positive_integer(raw_space, "room or hall") if raw_space else None
    space = db.session.get(VenueSpace, space_id) if space_id else None
    if (space_id and (not space or not space.active or space.venue_id != venue.id)) or (venue.spaces and not space):
        raise ValueError("Choose an active room or hall for this venue.")
    return venue, space


def venue_details(venue, space):
    return {
        "venue_id": venue.id,
        "venue_space_id": space.id if space else None,
        "venue": f"{venue.name} — {space.name}" if space else venue.name,
        "venue_key": venue_key(venue.name),
        "venue_address": venue.address,
        "venue_kind": venue.kind,
    }


def check_venue_schedule(venue, space, starts, ends, headcount, setup_minutes, teardown_minutes):
    from app.event_workflow import local_time
    if not venue.active or (space and (space.venue_id != venue.id or not space.active)) or (venue.spaces and not space):
        raise ValueError("The selected venue or room is no longer available for booking.")
    capacity = min(venue.capacity, space.capacity) if space else venue.capacity
    if headcount > capacity:
        raise ValueError(f"Expected attendance exceeds the maximum capacity of {capacity}.")
    if setup_minutes < venue.setup_minutes or teardown_minutes < venue.teardown_minutes:
        raise ValueError("Update the setup and teardown times to meet this venue's minimum requirements.")
    if venue.opens_at is not None and venue.closes_at is not None:
        first, last = local_time(starts), local_time(ends)
        for day in (first.date() - timedelta(days=1), first.date()):
            opens = datetime.combine(day, venue.opens_at, tzinfo=first.tzinfo)
            closes = datetime.combine(day, venue.closes_at, tzinfo=first.tzinfo)
            if closes <= opens:
                closes += timedelta(days=1)
            if opens <= first and last <= closes:
                break
        else:
            raise ValueError("The event, setup, and teardown must fall within the venue's booking hours.")
    blackouts = VenueBlackout.query.filter(
        VenueBlackout.venue_id == venue.id, VenueBlackout.starts_at < ends, VenueBlackout.ends_at > starts,
    )
    if space:
        blackouts = blackouts.filter(or_(VenueBlackout.space_id.is_(None), VenueBlackout.space_id == space.id))
    if db.session.scalar(db.select(blackouts.exists())):
        raise ValueError("The venue has a blackout during the event, setup, or teardown window.")


def check_event_venue(event):
    from app.event_workflow import _check_venue
    if event.venue_id is None:
        _check_venue(event.venue_key, event.blocking_starts_at, event.blocking_ends_at, event.id, lock=True)
        return
    venue = Venue.query.filter_by(id=event.venue_id).with_for_update().populate_existing().one()
    _check_venue(venue_key(venue.name), event.blocking_starts_at, event.blocking_ends_at, event.id,
                 lock=True, venue_id=venue.id, space_id=event.venue_space_id)
    space = db.session.get(VenueSpace, event.venue_space_id, populate_existing=True) if event.venue_space_id else None
    check_venue_schedule(venue, space, event.blocking_starts_at, event.blocking_ends_at,
                         event.expected_attendance, event.setup_minutes, event.teardown_minutes)


def included_resources(venue, space_id):
    return [
        resource for resource in venue.resources
        if resource.active and (resource.space_id is None or resource.space_id == space_id)
    ]


def venue_form_options(venues):
    return {
        venue.id: {
            "address": venue.address,
            "capacity": venue.capacity,
            "setup": venue.setup_minutes,
            "teardown": venue.teardown_minutes,
            "opens": venue.opens_at.strftime("%H:%M") if venue.opens_at else "",
            "closes": venue.closes_at.strftime("%H:%M") if venue.closes_at else "",
            "has_spaces": bool(venue.spaces),
            "spaces": [{"id": space.id, "name": space.name, "capacity": min(venue.capacity, space.capacity)}
                       for space in venue.spaces if space.active],
            "resources": [dict(
                name=row.name, space_id=row.space_id, inventory_id=(
                    row.inventory_id if row.inventory_item and row.inventory_item.is_active
                    and equivalent_units(row.unit, row.inventory_item.unit) else None
                ), quantity=row.quantity, unit=row.unit, included=row.included,
                requires_confirmation=row.requires_confirmation,
            ) for row in venue.resources if row.active],
        } for venue in venues
    }


def plan_venue_demand(event, values):
    """Defer inventory lines with potential venue coverage to the confirmation step."""
    retained = []
    if event.venue_needs:
        event.venue_needs.clear()
        db.session.flush()
    if event.venue_id is None:
        return values
    venue = db.session.get(Venue, event.venue_id)
    resources = included_resources(venue, event.venue_space_id)
    for line in values:
        item_id = line["inventory_id"]
        matching = [row for row in resources if item_id and row.inventory_id == item_id
                    and equivalent_units(row.unit, line["unit"])]
        allowed = min(line["quantity"], sum(row.quantity for row in matching))
        if not allowed:
            retained.append(line)
            continue
        event.venue_needs.append(EventVenueNeed(
            inventory_id=item_id, description=line["description"], unit=line["unit"], requested_quantity=line["quantity"],
            venue_limit=allowed, essential=line["essential"], reusable=line["reusable"],
            includes_paid_items=any(not row.included for row in matching),
        ))
    return retained


def confirm_venue(event, actor, form):
    from app.event_stock import add_event_line
    from app.event_workflow import _alert, local_time, manila_now, record_event
    if not event.venue_pending or event.status != "Approved":
        raise ValueError("This event is not awaiting venue confirmation.")
    if local_time(event.blocking_ends_at) <= manila_now():
        raise ValueError("This event has already passed its teardown time.")
    note = text_field(form.get("note"), "booking or supplier confirmation details", 500, required=event.venue_kind == "External")
    check_event_venue(event)
    venue = db.session.get(Venue, event.venue_id)
    resources = included_resources(venue, event.venue_space_id)
    for need in event.venue_needs:
        field = f"venue_quantity_{need.id}"
        supplied = form.get(field)
        amount = 0 if supplied == "0" else positive_integer(supplied, f"confirmed quantity for {need.description}")
        matching = [row for row in resources if row.inventory_id == need.inventory_id
                    and equivalent_units(row.unit, need.unit)]
        room_quantity = sum(row.quantity for row in matching if row.space_id is not None)
        shared_quantity = sum(row.quantity for row in matching if row.space_id is None)
        used_shared = db.session.scalar(select(func.coalesce(func.sum(EventVenueNeed.shared_confirmed_quantity), 0)).join(
            ManagedEvent, EventVenueNeed.event_id == ManagedEvent.id
        ).where(
            EventVenueNeed.inventory_id == need.inventory_id,
            ManagedEvent.id != event.id, ManagedEvent.venue_id == event.venue_id,
            ManagedEvent.status == "Approved", ManagedEvent.blocking_starts_at < event.blocking_ends_at,
            ManagedEvent.blocking_ends_at > event.blocking_starts_at,
        ))
        available = room_quantity + max(0, shared_quantity - used_shared)
        if amount > min(need.venue_limit, available):
            raise ValueError(f"Only {min(need.venue_limit, available)} {need.unit} of {need.description} "
                             "can be confirmed for this time, including shared venue stock.")
        need.confirmed_quantity = amount
        need.shared_confirmed_quantity = max(0, amount - room_quantity)
        gap = need.requested_quantity - amount
        if gap:
            item = db.session.get(InventoryItem, need.inventory_id)
            if not item or not item.is_active or not equivalent_units(need.unit, item.unit):
                raise ValueError(f"The inventory record for {need.description} has changed. Ask the organizer to revise the request.")
            add_event_line(event, inventory_id=need.inventory_id, quantity=gap, essential=need.essential,
                           reusable=need.reusable)
        record_event(event, actor, "venue_supply_confirmed",
                     f"{need.description}: {amount} {need.unit} from venue, {gap} {need.unit} from Admin Inventory.")
    event.venue_confirmed_at = utcnow()
    event.venue_confirmation_note = note or None
    event.override_reason = None
    record_event(event, actor, "venue_confirmed", note or None)
    _alert(event.requester_id, event, "The venue and its supplies were confirmed. Check any remaining inventory needs.",
           actor_id=actor.id)
