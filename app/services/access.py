from flask import abort
from flask_login import current_user
from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.orm import aliased

from app.models import ApprovalHistory, ReviewStep, ServiceRequest, User, utcnow
from app.review_support_models import ReviewCoverageState, ReviewDelegation
from extensions import db

DUTIES = ("manager", "supplies", "fleet", "finance")
ADMIN = ("admin", "super_admin")


def allowed(area, user=None):
    user = current_user if user is None else user
    return user.role in ADMIN or user.duty == area


def require(area):
    if not allowed(area):
        abort(403)


def manager_scope(user):
    return or_(ReviewStep.duty != "manager", ReviewStep.department_id == user.department_id)


def configured_reviewer(user):
    duty_matches = or_(
        and_(user.role.in_(ADMIN), ReviewStep.duty.in_(ADMIN)),
        user.duty == ReviewStep.duty,
    )
    return and_(
        user.is_active.is_(True),
        user.id != ServiceRequest.requester_id,
        manager_scope(user),
        or_(ReviewStep.email == func.lower(user.email), and_(ReviewStep.email.is_(None), duty_matches)),
    )


def reviewer_ids(step_id=None, user_id=None):
    """Find the people who may act on the current step, including bounded coverage."""
    candidate, primary = aliased(User), aliased(User)
    now = utcnow()
    assignment = (
        select(ReviewCoverageState.assignee_id)
        .where(ReviewCoverageState.step_id == ReviewStep.id)
        .correlate(ReviewStep)
        .scalar_subquery()
    )
    delegated = (
        select(ReviewDelegation.id)
        .join(primary, primary.id == ReviewDelegation.primary_id)
        .where(
            ReviewDelegation.backup_id == candidate.id,
            ReviewDelegation.revoked_at.is_(None),
            ReviewDelegation.starts_at <= now,
            ReviewDelegation.ends_at > now,
            configured_reviewer(primary),
        )
        .correlate(ReviewStep, ServiceRequest, candidate)
        .exists()
    )
    query = select(candidate.id).where(
        candidate.is_active.is_(True),
        candidate.id != ServiceRequest.requester_id,
        manager_scope(candidate),
        or_(
            candidate.id == assignment,
            and_(assignment.is_(None), or_(configured_reviewer(candidate), delegated)),
        ),
    )
    if user_id is not None:
        query = query.where(candidate.id == user_id)
    if step_id is not None:
        return (
            query.select_from(ReviewStep)
            .join(ServiceRequest)
            .join(candidate, true())
            .where(ReviewStep.id == step_id)
        )
    return query.correlate(ReviewStep, ServiceRequest)


def current_reviewers(step):
    return db.session.scalars(reviewer_ids(step_id=step.id)).all()


def waiting_steps():
    return ReviewStep.query.join(ServiceRequest).filter(
        ReviewStep.state == "Waiting", ServiceRequest.status == "Pending Approval"
    )


def eligible_steps(user):
    return waiting_steps().filter(reviewer_ids(user_id=user.id).exists())


def visible_requests(user):
    query = ServiceRequest.query
    if user.role in (*ADMIN, "staff"):
        return query
    rights = [
        ServiceRequest.requester_id == user.id,
        ServiceRequest.id.in_(eligible_steps(user).with_entities(ReviewStep.request_id).statement),
        ServiceRequest.id.in_(
            ApprovalHistory.query.with_entities(ApprovalHistory.request_id)
            .filter(func.lower(ApprovalHistory.approver_email) == user.email.lower())
            .statement
        ),
    ]
    if user.duty == "manager" and user.department_id:
        rights.append(ServiceRequest.department_id == user.department_id)
    request_type = {"supplies": "supplies", "fleet": "vehicle", "finance": "travel"}.get(user.duty)
    if request_type:
        rights.append(ServiceRequest.request_type == request_type)
    return query.filter(or_(*rights))
