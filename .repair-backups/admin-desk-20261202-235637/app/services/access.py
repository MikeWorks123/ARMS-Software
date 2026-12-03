from flask import abort
from flask_login import current_user
from sqlalchemy import func, or_

from app.models import ReviewStep, ServiceRequest

DUTIES = ("manager", "supplies", "fleet", "finance")
ADMIN = ("admin", "super_admin")


def allowed(area, user=None):
    user = current_user if user is None else user
    return user.role in ADMIN or user.duty == area


def require(area):
    if not allowed(area):
        abort(403)


def eligible_steps(user):
    query = ReviewStep.query.join(ServiceRequest).filter(
        ReviewStep.state == "Waiting",
        ServiceRequest.status == "Pending Approval",
        ServiceRequest.requester_id != user.id,
    )
    conditions = [ReviewStep.email == user.email.lower()]
    role = (
        ReviewStep.duty.in_(("admin", "super_admin"))
        if user.role in ADMIN
        else ReviewStep.duty == (user.duty or "")
    )
    area = ReviewStep.department_id == user.department_id if user.department_id else False
    conditions.append(ReviewStep.email.is_(None) & role & ((ReviewStep.duty != "manager") | area))
    return query.filter(or_(*conditions), (ReviewStep.duty != "manager") | area)


def visible_requests(user):
    q = ServiceRequest.query
    if user.role in (*ADMIN, "staff"):
        return q
    rights = [
        ServiceRequest.requester_id == user.id,
        ServiceRequest.id.in_(eligible_steps(user).with_entities(ReviewStep.request_id).statement),
    ]
    from app.models import ApprovalHistory

    rights.append(
        ServiceRequest.id.in_(
            ApprovalHistory.query.with_entities(ApprovalHistory.request_id)
            .filter(func.lower(ApprovalHistory.approver_email) == user.email.lower())
            .statement
        )
    )
    if user.duty == "manager" and user.department_id:
        rights.append(ServiceRequest.department_id == user.department_id)
    if user.duty in ("supplies", "fleet"):
        rights.append(ServiceRequest.request_type == ("supplies" if user.duty == "supplies" else "vehicle"))
    return q.filter(or_(*rights))
