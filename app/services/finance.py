from decimal import Decimal

from sqlalchemy import case, func, select

from app.finance_models import AnnualBudget, CostCenter, TravelSettlement
from app.models import Handover, ServiceRequest, SuppliesRequestItem
from extensions import db

MONEY_ZERO = Decimal("0.00")
OPEN = ("Submitted", "Pending Approval", "Approved", "In Progress")
REALIZED_TRAVEL = ("Approved for payment", "Paid", "Settled")


def cost_centers(user):
    return CostCenter.query.filter(
        db.or_(CostCenter.department_id.is_(None), CostCenter.department_id == user.department_id)
    ).order_by(CostCenter.code)


def spending_query(query):
    supply_amount = (
        select(func.coalesce(func.sum(case(
            (Handover.kind == "Pickup", Handover.quantity * SuppliesRequestItem.unit_cost),
            (Handover.kind == "Supply Return", -Handover.quantity * SuppliesRequestItem.unit_cost),
            else_=0,
        )), 0))
        .join(SuppliesRequestItem, Handover.line_id == SuppliesRequestItem.id)
        .where(Handover.request_id == ServiceRequest.id)
        .correlate(ServiceRequest)
        .scalar_subquery()
    )
    travel_amount = (
        select(TravelSettlement.total)
        .where(TravelSettlement.request_id == ServiceRequest.id, TravelSettlement.status.in_(REALIZED_TRAVEL))
        .correlate(ServiceRequest)
        .scalar_subquery()
    )
    actual = case(
        (ServiceRequest.request_type == "supplies", supply_amount),
        (ServiceRequest.request_type == "travel", func.coalesce(travel_amount, 0)),
        else_=0,
    )
    planned = func.coalesce(ServiceRequest.planned_cost, 0)
    remaining = case((planned > actual, planned - actual), else_=0)
    committed = case(
        ((ServiceRequest.request_type == "travel") & travel_amount.is_not(None), 0),
        (ServiceRequest.status.in_(OPEN), remaining),
        else_=0,
    )
    return query.with_entities(ServiceRequest, planned.label("planned"), committed.label("committed"), actual.label("actual"))


def budget_totals(center_id, year, exclude=None):
    query = ServiceRequest.query.filter_by(cost_center_id=center_id, budget_year=year)
    if exclude:
        query = query.filter(ServiceRequest.id != exclude)
    totals = spending_query(query).subquery()
    return db.session.execute(select(
        func.coalesce(func.sum(totals.c.committed), 0),
        func.coalesce(func.sum(totals.c.actual), 0),
    )).one()


def allocate(item, user, data):
    if not data.get("cost_center_id"):
        if item.request_type in ("travel", "supplies") and cost_centers(user).first():
            raise ValueError("Choose a cost center for this request.")
        return
    center = cost_centers(user).filter_by(id=data["cost_center_id"]).with_for_update().one_or_none()
    if center is None:
        raise ValueError("Choose a cost center available to your department.")
    if item.travel_details:
        year = item.travel_details.departure_date.year
        planned = item.travel_details.estimated_cost or MONEY_ZERO
    elif item.supplies_details:
        year = item.supplies_details.required_date.year
        planned = sum((line.unit_cost or MONEY_ZERO) * line.quantity for line in item.supplies_details.items)
    else:
        year = data["departure_at"].year
        planned = MONEY_ZERO
    if planned >= 10**12:
        raise ValueError("The estimated cost is too large.")
    budget = AnnualBudget.query.filter_by(cost_center_id=center.id, year=year).first()
    committed, actual = budget_totals(center.id, year, exclude=item.id)
    item.cost_center_id, item.budget_year, item.planned_cost = center.id, year, planned
    item.finance_required = bool(budget and planned and committed + actual + planned > budget.limit)
