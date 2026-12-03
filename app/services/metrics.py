from datetime import timezone
from decimal import Decimal

from sqlalchemy import func

from app.finance_models import TravelSettlement
from app.models import (
    ApprovalHistory,
    Handover,
    ReviewStep,
    ServiceRequest,
    TravelRequest,
    Vehicle,
    VehicleRequest,
    utcnow,
)
from app.review_support import APPROVAL_DUE, overdue_steps

DETAIL_ROWS = 20
DECIDED_REQUEST_STATUSES = ("Approved", "In Progress", "Completed", "Rejected")


def hours_between(start, end):
    # SQLite returns naive UTC datetimes for these event timestamps.
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
    return (end - start).total_seconds() / 3600


def approval_times(scope, decisions):
    return (
        ApprovalHistory.query.with_entities(
            ApprovalHistory.request_id.label("request_id"), func.max(ApprovalHistory.decided_at).label("stamp")
        )
        .filter(
            ApprovalHistory.request_id.in_(scope),
            ApprovalHistory.decision.in_(decisions),
            ApprovalHistory.decided_at.is_not(None),
        )
        .group_by(ApprovalHistory.request_id)
        .subquery()
    )


def handover_times(scope, kind, aggregation):
    return (
        Handover.query.with_entities(
            Handover.request_id.label("request_id"), aggregation(Handover.occurred_at).label("stamp")
        )
        .filter(Handover.request_id.in_(scope), Handover.kind == kind)
        .group_by(Handover.request_id)
        .subquery()
    )


def elapsed(start, end, label=None):
    value = hours_between(start, end)
    if value < 0:
        return None
    display = (f"{value:,.1f} h",) if label is None else (label, f"{value:,.1f} h")
    return value, display


def collect(query, format_row, page):
    first = (page - 1) * DETAIL_ROWS
    values = []
    count = 0
    total = 0
    for request_id, reference, *fields in query.yield_per(250):
        result = format_row(*fields)
        if result is None:
            continue
        value, display = result
        if first <= count < first + DETAIL_ROWS:
            values.append((request_id, reference, display))
        total += value
        count += 1
    return {
        "count": count,
        "total": total,
        "average": total / count if count else None,
        "rows": values,
        "has_previous": page > 1,
        "has_next": first + DETAIL_ROWS < count,
    }


def travel_variance(estimated, actual, status):
    estimated = estimated if estimated is not None else Decimal("0")
    difference = actual - estimated
    return difference, (f"{estimated:,.2f}", f"{actual:,.2f}", f"{difference:+,.2f}", status)


def operational_metrics(query, selected=None, page=1):
    scope = query.with_entities(ServiceRequest.id).order_by(None).statement
    details = query.with_entities(ServiceRequest.id, ServiceRequest.reference_no)
    now = utcnow()

    final = approval_times(scope, ("Approved", "Rejected"))
    approvals = (
        details.add_columns(ServiceRequest.created_at, final.c.stamp, ServiceRequest.status)
        .join(final, final.c.request_id == ServiceRequest.id)
        .filter(ServiceRequest.status.in_(DECIDED_REQUEST_STATUSES), ServiceRequest.created_at.is_not(None))
        .order_by(final.c.stamp.desc(), ServiceRequest.id.desc())
    )

    late = (
        overdue_steps()
        .filter(ReviewStep.request_id.in_(scope))
        .with_entities(ServiceRequest.id, ServiceRequest.reference_no, ReviewStep.stage, ReviewStep.waiting_since)
        .order_by(ReviewStep.waiting_since, ReviewStep.id)
    )

    approved = approval_times(scope, ("Approved",))
    picked_up = handover_times(scope, "Pickup", func.min)
    pickups = (
        details.add_columns(approved.c.stamp, picked_up.c.stamp)
        .join(approved, approved.c.request_id == ServiceRequest.id)
        .join(picked_up, picked_up.c.request_id == ServiceRequest.id)
        .filter(ServiceRequest.request_type == "supplies")
        .order_by(picked_up.c.stamp.desc(), ServiceRequest.id.desc())
    )

    checked_out = handover_times(scope, "Checkout", func.min)
    returned = handover_times(scope, "Return", func.max)
    usage = (
        details.add_columns(checked_out.c.stamp, returned.c.stamp, Vehicle.plate_number)
        .join(checked_out, checked_out.c.request_id == ServiceRequest.id)
        .join(returned, returned.c.request_id == ServiceRequest.id)
        .join(VehicleRequest, VehicleRequest.request_id == ServiceRequest.id)
        .outerjoin(Vehicle, Vehicle.id == VehicleRequest.vehicle_id)
        .filter(ServiceRequest.request_type == "vehicle")
        .order_by(returned.c.stamp.desc(), ServiceRequest.id.desc())
    )

    trips = (
        details.add_columns(TravelRequest.estimated_cost, TravelSettlement.total, TravelSettlement.status)
        .join(TravelRequest, TravelRequest.request_id == ServiceRequest.id)
        .join(TravelSettlement, TravelSettlement.request_id == ServiceRequest.id)
        .filter(TravelSettlement.status.in_(("Approved for payment", "Paid", "Settled")))
        .order_by(TravelSettlement.updated_at.desc(), ServiceRequest.id.desc())
    )

    queries = {
        "approvals": (approvals, elapsed),
        "overdue": (late, lambda stage, waiting: elapsed(waiting, now, f"Stage {stage}")),
        "pickups": (pickups, elapsed),
        "fleet": (usage, lambda checkout, returned_at, plate: elapsed(checkout, returned_at, plate or "Unassigned")),
        "travel": (trips, travel_variance),
    }
    results = {
        key: collect(metric_query, formatter, page if key == selected else 1)
        for key, (metric_query, formatter) in queries.items()
    }
    return results, int(APPROVAL_DUE.total_seconds() / 3600)
