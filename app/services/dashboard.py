from datetime import datetime, time, timedelta, timezone

from flask import url_for
from sqlalchemy import func, or_

from app.desk import ACTIVE
from app.event_calendar import MANILA, event_datetime, local_event_time
from app.event_models import ManagedEvent
from app.event_views import missing_essentials, pending_venue
from app.event_workflow import visible_events
from app.models import InventoryItem, ReviewStep, ServiceRequest, VehicleRequest, utcnow
from app.services.access import allowed, eligible_steps


def upcoming_events(scope, now):
    visible_ids = scope.with_entities(ManagedEvent.id).statement
    has_detail = ManagedEvent.id.in_(visible_ids)
    query = ManagedEvent.query.filter(
        ManagedEvent.status == "Approved", ManagedEvent.ends_at > now,
        or_(ManagedEvent.visibility == "Company", has_detail),
    )
    records = query.with_entities(
        ManagedEvent.id, ManagedEvent.name, ManagedEvent.venue, ManagedEvent.starts_at,
        has_detail.label("has_detail"),
    ).order_by(ManagedEvent.starts_at, ManagedEvent.id).limit(5)
    events = []
    for record in records:
        starts_at = local_event_time(record.starts_at)
        events.append({
            "name": record.name, "venue": record.venue,
            "day": starts_at.day, "month": starts_at.strftime("%b").upper(),
            "date": starts_at.date().isoformat(), "when": event_datetime(record.starts_at),
            "url": url_for("events.detail", event_id=record.id) if record.has_detail else None,
        })
    return query.count(), events


def needs_attention(user, event_scope, now, returns, low_stock):
    attention = []
    if allowed("admin", user):
        venues = event_scope.filter(
            ManagedEvent.status == "Approved", ManagedEvent.ends_at > now, pending_venue(),
        ).with_entities(ManagedEvent.id, ManagedEvent.name, ManagedEvent.starts_at).order_by(
            ManagedEvent.starts_at, ManagedEvent.id,
        ).limit(2)
        for venue in venues:
            attention.append({
                "icon": "venue", "title": "Confirm venue and supplies", "detail": venue.name,
                "badge": "Pending", "url": url_for("events.detail", event_id=venue.id),
            })

    shortages = event_scope.filter(
        ManagedEvent.status == "Approved", ManagedEvent.ends_at > now, ~pending_venue(),
        missing_essentials(), ManagedEvent.override_reason.is_(None),
    )
    if not allowed("supplies", user):
        shortages = shortages.filter(or_(ManagedEvent.assignee_id == user.id, ManagedEvent.requester_id == user.id))
    sources = shortages.with_entities(ManagedEvent.id, ManagedEvent.name).order_by(
        ManagedEvent.starts_at, ManagedEvent.id,
    ).limit(2)
    for event in sources:
        attention.append({
            "icon": "stock", "title": "Check stock shortages", "detail": event.name,
            "badge": "Items pending", "url": url_for("events.detail", event_id=event.id),
        })

    for trip in returns:
        overdue = local_event_time(trip.return_at) < now
        attention.append({
            "icon": "vehicle", "title": "Vehicle return overdue" if overdue else "Vehicle return due",
            "detail": f"{trip.title} · {event_datetime(trip.return_at)}",
            "badge": "Overdue" if overdue else "Due today",
            "url": url_for("requests_bp.track_request", request_id=trip.id),
        })

    reviews = eligible_steps(user).with_entities(
        ReviewStep.request_id, ServiceRequest.title, ReviewStep.waiting_since,
    ).order_by(ReviewStep.waiting_since, ReviewStep.id).limit(2)
    for review in reviews:
        attention.append({
            "icon": "approval", "title": "Review request", "detail": review.title,
            "badge": "Awaiting approval",
            "url": url_for("requests_bp.track_request", request_id=review.request_id),
        })

    for item in low_stock:
        attention.append({
            "icon": "stock", "title": "Review low stock",
            "detail": f"{item.name} · {item.available_quantity} {item.unit or 'units'} available",
            "badge": "Low stock", "url": url_for("portal.edit_entry", catalog="inventory", entry_id=item.id),
        })
    return attention[:6]


def dashboard_data(user, request_scope):
    now = utcnow()
    today = now.astimezone(MANILA).date()
    event_scope = visible_events(user)
    counts = dict(request_scope.with_entities(ServiceRequest.status, func.count(ServiceRequest.id)).group_by(
        ServiceRequest.status,
    ).all())
    event_count, events = upcoming_events(event_scope, now)
    metrics = [
        {"icon": "requests", "label": "Open requests", "count": sum(counts.get(status, 0) for status in ACTIVE),
         "url": url_for("requests_bp.list_requests")},
        {"icon": "approval", "label": "Pending approvals", "count": counts.get("Pending Approval", 0),
         "url": url_for("requests_bp.list_requests", status="Pending Approval")},
        {"icon": "calendar", "label": "Upcoming events", "count": event_count, "url": url_for("events.calendar")},
    ]

    trips, stock = [], []
    if allowed("supplies", user):
        available = func.coalesce(InventoryItem.quantity_on_hand, 0) - InventoryItem.reserved_quantity
        low_stock = InventoryItem.query.filter(InventoryItem.is_active.is_(True), available <= InventoryItem.reorder_level)
        stock = low_stock.order_by(available, InventoryItem.name, InventoryItem.id).limit(2).all()

    if allowed("fleet", user):
        tomorrow = datetime.combine(today + timedelta(days=1), time.min, tzinfo=MANILA).astimezone(timezone.utc)
        due = request_scope.join(ServiceRequest.vehicle_details).filter(
            ServiceRequest.status == "In Progress", VehicleRequest.return_at < tomorrow,
        )
        trips = due.with_entities(ServiceRequest.id, ServiceRequest.title, VehicleRequest.return_at).order_by(
            VehicleRequest.return_at, ServiceRequest.id,
        ).limit(2).all()
        metrics.append({"icon": "vehicle", "label": "Vehicle returns due", "count": due.count(),
                        "url": url_for("fleet.overview")})
    elif allowed("supplies", user):
        metrics.append({"icon": "stock", "label": "Low-stock items", "count": low_stock.count(),
                        "url": url_for("admin.inventory", active="1", stock="low")})
    else:
        metrics.append({"icon": "complete", "label": "Completed requests", "count": counts.get("Completed", 0),
                        "url": url_for("requests_bp.list_requests", status="Completed")})

    return {
        "metrics": metrics, "upcoming": events, "attention": needs_attention(user, event_scope, now, trips, stock),
        "today": today, "is_admin": allowed("admin", user),
        "requests": request_scope.order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc()).limit(10).all(),
    }
