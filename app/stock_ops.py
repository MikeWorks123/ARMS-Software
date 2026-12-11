from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from app.inventory_units import equivalent_units
from app.models import Handover, InventoryItem, ServiceRequest, SuppliesRequest, SuppliesRequestItem
from app.requests.validation import positive_integer, text_field
from app.services.access import require
from app.services.events import notify, record
from app.services.listing import paginate, search
from app.services.custom_fields import filter_records, form_values, save_values
from app.services.stock_service import change_stock, locked_stock, quantities_recorded, settle_supplies
from app.stock_models import PurchaseLine, PurchaseOrder, StockMovement
from extensions import db

stock = Blueprint("stock", __name__)
OPEN_ORDERS = ("Ordered", "Partially received")
PICKUP_STATUSES = ("Approved", "In Progress")


@stock.get("/stock")
@login_required
def overview():
    require("supplies")
    orders = search(PurchaseOrder.query, PurchaseOrder.reference, PurchaseOrder.supplier, key="order_search")
    status = request.args.get("status")
    if status:
        orders = orders.filter_by(status=status)
    orders = filter_records('purchase_orders', orders)
    current_page = paginate(orders.order_by(PurchaseOrder.id.desc()))
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name, InventoryItem.id).all()
    on_order = dict(
        db.session.query(PurchaseLine.inventory_id, func.sum(PurchaseLine.quantity - PurchaseLine.received))
        .join(PurchaseOrder).filter(PurchaseOrder.status.in_(OPEN_ORDERS))
        .group_by(PurchaseLine.inventory_id).all()
    )
    today = datetime.now(timezone(timedelta(hours=8))).date()
    overdue = (
        ServiceRequest.query.join(ServiceRequest.supplies_details).filter(
            ServiceRequest.status.in_(PICKUP_STATUSES),
            SuppliesRequest.holds_stock.is_(True), SuppliesRequest.required_date < today,
        ).order_by(SuppliesRequest.required_date, ServiceRequest.id).limit(50).all()
    )
    ledger = StockMovement.query
    item_filter = request.args.get("ledger_item", type=int)
    if item_filter:
        ledger = ledger.filter_by(inventory_id=item_filter)
    return render_template(
        "stock_overview.html", page=current_page, items=items, overdue=overdue, on_order=on_order,
        movements=ledger.order_by(StockMovement.id.desc()).limit(50).all(),
        statuses=("Draft", *OPEN_ORDERS, "Received", "Cancelled", "Closed short"),
    )


@stock.route("/stock/orders/new", methods=["GET", "POST"])
@login_required
def new_order():
    require("supplies")
    if request.method == "POST":
        try:
            supplier = text_field(request.form.get("supplier"), "a supplier", 150)
            notes = text_field(request.form.get("notes"), "notes", 500, required=False)
            expected = date.fromisoformat(request.form["expected"]) if request.form.get("expected") else None
            order = PurchaseOrder(
                reference="PO-" + uuid4().hex[:12].upper(), supplier=supplier, notes=notes,
                expected_on=expected, creator_id=current_user.id,
            )
            db.session.add(order)
            db.session.flush()
            add_line(order)
            save_values('purchase_orders', order, form_values('purchase_orders', request.form))
            record("STOCK_ORDER_CREATED", f"{order.reference} created for {supplier}.")
            db.session.commit()
            flash("Purchase order created.", "success")
            return redirect(url_for("stock.order_detail", key=order.id))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    return render_template("stock_new_order.html", items=items)


def add_line(order):
    item = db.get_or_404(InventoryItem, positive_integer(request.form.get("inventory_id"), "stock item"))
    quantity = positive_integer(request.form.get("quantity"), "quantity")
    if not item.is_active:
        raise ValueError("Choose an active stock item.")
    if any(line.inventory_id == item.id for line in order.lines):
        raise ValueError("This item is already on this order. Update its existing line.")
    db.session.add(PurchaseLine(order=order, inventory_id=item.id, unit=item.unit or "pcs", quantity=quantity))


@stock.get("/stock/orders/<int:key>")
@login_required
def order_detail(key):
    require("supplies")
    order = db.get_or_404(PurchaseOrder, key)
    choices = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    receipts = StockMovement.query.filter_by(order_id=order.id, kind="Purchase received").order_by(StockMovement.id.desc()).all()
    return render_template("stock_order.html", order=order, receipts=receipts, items=choices)


@stock.post("/stock/orders/<int:key>/<any(add,update,remove,place,receive,close):action>")
@login_required
def order_action(key, action):
    require("supplies")
    order = db.get_or_404(PurchaseOrder, key, with_for_update=True)
    try:
        if action in ("add", "update", "remove", "place") and order.status != "Draft":
            raise ValueError("Only draft orders can change their lines or be placed.")
        if action == "add":
            add_line(order)
        elif action in ("update", "remove"):
            line = order_line(order)
            if action == "remove":
                db.session.delete(line)
            else:
                line.quantity = positive_integer(request.form.get("quantity"), "quantity")
        elif action == "place":
            if not order.lines:
                raise ValueError("Add a line before placing this order.")
            validate_order_units(order)
            order.status = "Ordered"
        elif action == "receive":
            receive_line(order, order_line(order))
        else:
            if order.status not in ("Draft", *OPEN_ORDERS):
                raise ValueError("This order is already closed.")
            reason = text_field(request.form.get("reason"), "a closing reason", 300)
            order.status = "Closed short" if any(line.received for line in order.lines) else "Cancelled"
            record("STOCK_ORDER_CLOSED", f"{order.reference}: {order.status}. {reason}")
        if action in ("place", "add", "update", "remove"):
            record("STOCK_ORDER_UPDATED", f"{order.reference}: {action}.")
        db.session.commit()
        flash("Purchase order updated.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    return redirect(url_for("stock.order_detail", key=key))


def validate_order_units(order):
    current_units = {
        item.id: item.unit
        for item in InventoryItem.query.filter(
            InventoryItem.id.in_([line.inventory_id for line in order.lines])
        ).order_by(InventoryItem.id).with_for_update()
    }
    if any(not equivalent_units(current_units[line.inventory_id], line.unit) for line in order.lines):
        raise ValueError("A catalog unit changed. Remove and re-add the affected line before placing the order.")


def order_line(order):
    line_id = positive_integer(request.form.get("line_id"), "purchase line")
    return PurchaseLine.query.filter_by(id=line_id, order_id=order.id).first_or_404()


def receive_line(order, line):
    if order.status not in OPEN_ORDERS:
        raise ValueError("Only placed orders can receive deliveries.")
    if request.form.get("received", type=int) != line.received:
        raise ValueError("This line changed. Review recent receipts before recording another delivery.")
    quantity = positive_integer(request.form.get("quantity"), "received quantity")
    if quantity > line.quantity - line.received:
        raise ValueError("The delivery exceeds the remaining order quantity.")
    item = locked_stock(line.inventory_id)
    if not equivalent_units(item.unit, line.unit):
        raise ValueError("The catalog unit changed. Correct the unit before receiving this order.")
    delivery = text_field(request.form.get("delivery"), "a delivery reference", 200)
    change_stock(
        item, kind="Purchase received", on_hand_delta=quantity,
        reason=f"{order.reference}, delivery {delivery}.", order_id=order.id,
    )
    line.received += quantity
    order.status = "Received" if all(entry.received == entry.quantity for entry in order.lines) else "Partially received"


@stock.route("/stock/items/<int:key>/count", methods=["GET", "POST"])
@login_required
def reconcile(key):
    require("supplies")
    item = db.get_or_404(InventoryItem, key, with_for_update=request.method == "POST")
    if request.method == "POST":
        try:
            on_hand = item.quantity_on_hand or 0
            if request.form.get("on_hand", type=int) != on_hand or request.form.get("reserved", type=int) != item.reserved_quantity:
                raise ValueError("Stock changed while you were counting. Recheck the balance and try again.")
            raw = request.form.get("counted", "").strip()
            quantity = 0 if raw == "0" else positive_integer(raw, "counted quantity")
            if quantity < item.reserved_quantity:
                raise ValueError("The count is below reserved stock. Review and release the affected holds first.")
            reason = text_field(request.form.get("reason"), "a count reason", 300)
            change_stock(item, kind="Physical count", on_hand_delta=quantity - on_hand, reason=reason)
            db.session.commit()
            flash("Physical count recorded.", "success")
            return redirect(url_for("stock.overview", ledger_item=key))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
    return render_template("stock_reconcile.html", item=item)


@stock.post("/stock/requests/<int:key>/<any(release,return):action>")
@login_required
def request_action(key, action):
    require("supplies")
    item = db.get_or_404(ServiceRequest, key, with_for_update=True)
    if not item.supplies_details:
        abort(404)
    try:
        reason = text_field(request.form.get("reason"), "a reason", 300)
        if len(item.handovers) != request.form.get("version", type=int):
            raise ValueError("This request changed. Review its handovers and try again.")
        if action == "release":
            release_pickup(item, reason)
        else:
            return_pickup(item, reason)
        db.session.commit()
        flash("Supply fulfillment updated.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    return redirect(url_for("requests_bp.track_request", request_id=key))


def release_pickup(item, reason):
    details = item.supplies_details
    if item.status not in PICKUP_STATUSES or not details.holds_stock:
        raise ValueError("There is no remaining reserved stock to release.")
    has_pickups = any(h.kind == "Pickup" for h in item.handovers)
    settle_supplies(details, approved=False, reason=reason)
    item.status = "Completed" if has_pickups else "Cancelled"
    item.workflow_status = "Pickup closed"
    record("PICKUP_BALANCE_RELEASED", reason, item.id)
    notify(item.requester_id, item.id, f"{item.reference_no}: the uncollected supply balance was released.")


def return_pickup(item, reason):
    line_id = positive_integer(request.form.get("line_id"), "supply line")
    line = SuppliesRequestItem.query.filter_by(id=line_id, supplies_request_id=item.supplies_details.id).first_or_404()
    if line.inventory_item_id is None:
        raise ValueError("This request line has no linked catalog item. Reconcile the physical stock instead.")
    quantity = positive_integer(request.form.get("quantity"), "returned quantity")
    collected = quantities_recorded(item.handovers, "Pickup")[line.id]
    returned = quantities_recorded(item.handovers, "Supply Return")[line.id]
    if quantity > collected - returned:
        raise ValueError("The return exceeds the quantity collected and still outstanding.")
    stock_item = locked_stock(line.inventory_item_id)
    if not equivalent_units(stock_item.unit, line.unit):
        raise ValueError("The catalog unit has changed. Reconcile the physical stock in its current unit instead.")
    person = text_field(request.form.get("person"), "the returner's name", 150)
    change_stock(
        stock_item, kind="Supply return", reason=f"Returned by {person}. {reason}",
        on_hand_delta=quantity, request_id=item.id,
    )
    db.session.add(Handover(
        request_id=item.id, actor_id=current_user.id, kind="Supply Return", person=person,
        line_id=line.id, quantity=quantity,
    ))
    notify(item.requester_id, item.id, f"{item.reference_no}: return of {quantity} {line.unit} of {line.item_name} recorded.")
