from calendar import month_abbr
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_

from app.models import ActivityLog, InventoryItem
from app.stock_models import PurchaseLine, PurchaseOrder, StockMovement
from extensions import db

MANILA = timezone(timedelta(hours=8))
KNOWN_PLACED = ("Ordered", "Partially received", "Received", "Closed short")
OPEN_ORDERS = ("Ordered", "Partially received")


def manila_period(timestamp):
    # PostgreSQL returns aware datetimes. The SQLite test engine stores UTC
    # datetimes without their offset.
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    local = timestamp.astimezone(MANILA)
    return local.year, local.month


def placed_orders(start, end, item_id):
    placed_events = (
        db.session.query(PurchaseOrder.id.label("order_id"), func.min(ActivityLog.created_at).label("placed_at"))
        .join(
            ActivityLog,
            and_(
                ActivityLog.action == "STOCK_ORDER_UPDATED",
                ActivityLog.details == PurchaseOrder.reference + ": place.",
            ),
        )
        .group_by(PurchaseOrder.id)
        .subquery()
    )
    placed_on = func.coalesce(placed_events.c.placed_at, PurchaseOrder.created_at)
    query = (
        db.session.query(
            PurchaseOrder.id, placed_on.label("placed_on"), placed_events.c.placed_at.label("recorded_placement")
        )
        .outerjoin(placed_events, placed_events.c.order_id == PurchaseOrder.id)
        .filter(
            PurchaseOrder.status != "Draft",
            or_(placed_events.c.placed_at.is_not(None), PurchaseOrder.status.in_(KNOWN_PLACED)),
            placed_on >= start,
            placed_on < end,
        )
    )
    if item_id is not None:
        query = query.filter(PurchaseOrder.lines.any(PurchaseLine.inventory_id == item_id))
    return query.subquery()


def receipt_entries(start, end, item_id):
    delta = StockMovement.on_hand_after - StockMovement.on_hand_before
    query = (
        db.session.query(StockMovement.occurred_at, StockMovement.inventory_id, PurchaseLine.unit, delta)
        .outerjoin(PurchaseLine, and_(
            PurchaseLine.order_id == StockMovement.order_id,
            PurchaseLine.inventory_id == StockMovement.inventory_id,
        ))
        .filter(
            StockMovement.kind == "Purchase received", StockMovement.order_id.is_not(None),
            StockMovement.occurred_at >= start, StockMovement.occurred_at < end, delta > 0,
        )
    )
    if item_id is not None:
        query = query.filter(StockMovement.inventory_id == item_id)
    return query


def purchasing_dashboard(year, item_id=None, compare=True):
    """Purchase activity uses Manila calendar periods and historical line units."""
    if not 1900 <= year <= 9998:
        raise ValueError("Choose a year between 1900 and 9998.")
    prior = year - 1 if compare else None
    earliest = max(1900, year - 4)
    start = datetime(earliest, 1, 1, tzinfo=MANILA).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=MANILA).astimezone(timezone.utc)
    orders = placed_orders(start, end, item_id)

    orders_by_month, receipts_by_month = Counter(), Counter()
    orders_by_year, receipts_by_year = Counter(), Counter()
    fallback_count = 0
    for placed_on, recorded_placement in db.session.query(orders.c.placed_on, orders.c.recorded_placement):
        period = manila_period(placed_on)
        orders_by_month[period] += 1
        orders_by_year[period[0]] += 1
        if period[0] == year and recorded_placement is None:
            fallback_count += 1

    ordered_by_item, received_by_item = defaultdict(Counter), defaultdict(Counter)
    lines = db.session.query(PurchaseLine.inventory_id, PurchaseLine.unit, PurchaseLine.quantity, orders.c.placed_on)
    lines = lines.join(orders, orders.c.id == PurchaseLine.order_id)
    if item_id is not None:
        lines = lines.filter(PurchaseLine.inventory_id == item_id)
    for inventory_id, unit, quantity, placed_on in lines:
        period = manila_period(placed_on)
        if period[0] in (year, prior):
            ordered_by_item[inventory_id, unit][period] += quantity

    unmatched_receipts = 0
    for occurred_at, inventory_id, unit, quantity in receipt_entries(start, end, item_id):
        period = manila_period(occurred_at)
        receipts_by_month[period] += 1
        receipts_by_year[period[0]] += 1
        if period[0] in (year, prior):
            if unit is None:
                unmatched_receipts += 1
            else:
                received_by_item[inventory_id, unit][period] += quantity

    open_lines = db.session.query(PurchaseLine.order_id, PurchaseLine.inventory_id, PurchaseLine.unit,
                                  PurchaseLine.quantity - PurchaseLine.received).join(PurchaseOrder)
    open_lines = open_lines.filter(PurchaseOrder.status.in_(OPEN_ORDERS), PurchaseLine.received < PurchaseLine.quantity)
    if item_id is not None:
        open_lines = open_lines.filter(PurchaseLine.inventory_id == item_id)
    open_orders, outstanding_by_item = set(), Counter()
    outstanding_lines = 0
    for order_id, inventory_id, unit, quantity in open_lines:
        open_orders.add(order_id)
        outstanding_lines += 1
        outstanding_by_item[inventory_id, unit] += quantity

    inventory = InventoryItem.query.order_by(InventoryItem.name, InventoryItem.sku, InventoryItem.id).all()
    item_choices = [{"id": item.id, "sku": item.sku, "name": item.name, "unit": item.unit or "pcs"} for item in inventory]
    items, item_monthly, low_stock_items = [], [], 0
    activity = defaultdict(set)
    for inventory_id, unit in (ordered_by_item.keys() | received_by_item.keys() | outstanding_by_item.keys()):
        activity[inventory_id].add(unit)
    for item in inventory:
        if item_id is not None and item.id != item_id:
            continue
        current_unit = item.unit or "pcs"
        below_reorder = bool(item.is_active and item.available_quantity <= (item.reorder_level or 0))
        if below_reorder:
            low_stock_items += 1
        units = activity[item.id]
        if below_reorder or item_id is not None:
            units.add(current_unit)
        for unit in sorted(units):
            key = item.id, unit
            ordered, received = ordered_by_item[key], received_by_item[key]
            month_rows = [
                {
                    "label": month_abbr[month],
                    "ordered": ordered[year, month], "received": received[year, month],
                    "prior_ordered": ordered[prior, month] if prior else None,
                    "prior_received": received[prior, month] if prior else None,
                }
                for month in range(1, 13)
            ]
            items.append({
                "item_id": item.id, "sku": item.sku, "name": item.name, "unit": unit,
                "ordered": sum(row["ordered"] for row in month_rows),
                "received": sum(row["received"] for row in month_rows),
                "prior_ordered": sum(row["prior_ordered"] for row in month_rows) if prior else None,
                "prior_received": sum(row["prior_received"] for row in month_rows) if prior else None,
                "outstanding": outstanding_by_item[key],
                "available": item.available_quantity if unit == current_unit else None,
                "reorder_level": item.reorder_level if unit == current_unit else None,
                "low_stock": below_reorder and unit == current_unit,
            })
            if item_id is not None:
                item_monthly.append({"unit": unit, "months": month_rows})

    return {
        "year": year, "prior_year": prior, "item_id": item_id,
        "months": [
            {
                "label": month_abbr[month],
                "orders": orders_by_month[year, month], "receipts": receipts_by_month[year, month],
                "prior_orders": orders_by_month[prior, month] if prior else None,
                "prior_receipts": receipts_by_month[prior, month] if prior else None,
            }
            for month in range(1, 13)
        ],
        "years": [
            {"label": str(trend_year), "orders": orders_by_year[trend_year], "receipts": receipts_by_year[trend_year]}
            for trend_year in range(earliest, year + 1)
        ],
        "kpis": {
            "orders": orders_by_year[year], "receipts": receipts_by_year[year],
            "prior_orders": orders_by_year[prior] if prior else None,
            "prior_receipts": receipts_by_year[prior] if prior else None,
            "open_orders": len(open_orders), "outstanding_lines": outstanding_lines,
            "low_stock_items": low_stock_items,
        },
        "items": items, "item_monthly": item_monthly, "item_choices": item_choices,
        "created_date_fallback": fallback_count, "unmatched_receipts": unmatched_receipts,
    }
