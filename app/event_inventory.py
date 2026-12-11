from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user, login_required

from app.event_stock import inventory_options, move_line, reserve_event_stock, source_wishlist, wishlist_review
from app.event_stock_models import EventInventoryLine
from app.event_workflow import event_for, event_permissions
from app.services.access import ADMIN
from app.stock_models import PurchaseOrder
from extensions import db


event_inventory = Blueprint("event_inventory", __name__, url_prefix="/events")


@event_inventory.app_context_processor
def event_inventory_helpers():
    return {"event_inventory_context": event_inventory_context}


def event_inventory_context(event):
    stock_allowed = event_permissions(event, current_user)["stock"]
    can_supply = stock_allowed and event.status == "Approved" and not event.venue_pending
    can_review = can_supply and current_user.role in ADMIN and current_user.id != event.requester_id
    sourcing = can_supply and any(
        line.active and line.wishlist and line.wishlist.status in ("Approved", "Sourcing")
        for line in event.inventory_lines
    )
    return {
        "can_supply": can_supply, "can_check_in": stock_allowed, "can_review": can_review,
        "items": inventory_options() if sourcing else [],
        "orders": PurchaseOrder.query.filter(PurchaseOrder.status != "Cancelled")
        .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc()).all() if sourcing else [],
    }


@event_inventory.post("/<int:event_id>/stock/allocate")
@login_required
def allocate(event_id):
    event = event_for(event_id, current_user, lock=True)
    if event.status != "Approved" or event.venue_pending or not event_permissions(event, current_user)["stock"]:
        abort(403)
    try:
        reserve_event_stock(event, current_user)
        db.session.commit()
        flash("Stock allocation updated.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    return redirect(url_for("events.detail", event_id=event_id) + "#event-inventory")


@event_inventory.post("/<int:event_id>/stock/<int:line_id>/<action>")
@login_required
def line_action(event_id, line_id, action):
    if action not in ("pickup", "return", "write_off", "release", "approve", "decline", "source"):
        abort(404)
    event = event_for(event_id, current_user, lock=True)
    if not event_permissions(event, current_user)["stock"]:
        abort(403)
    if (event.status != "Approved" or event.venue_pending) and action not in ("return", "write_off"):
        abort(403)
    if action in ("approve", "decline") and (current_user.role not in ADMIN or current_user.id == event.requester_id):
        abort(403)
    line = EventInventoryLine.query.filter_by(id=line_id, event_id=event.id, active=True).one_or_none()
    if line is None:
        abort(404)
    try:
        if action in ("approve", "decline"):
            wishlist_review(event, line, action, request.form, current_user)
        elif action == "source":
            source_wishlist(event, line, request.form, current_user)
        else:
            move_line(event, line, action, request.form, current_user)
        db.session.commit()
        flash("Event inventory updated.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    return redirect(url_for("events.detail", event_id=event_id) + "#event-inventory")