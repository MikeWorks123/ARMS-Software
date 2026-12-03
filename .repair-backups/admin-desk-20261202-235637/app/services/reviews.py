from flask import abort
from sqlalchemy import func

from app.models import ApprovalHistory, ApprovalRule, ReviewStep, User, utcnow
from app.services.access import ADMIN, eligible_steps
from app.services.events import notify, record
from app.services.stock_service import settle_supplies
from extensions import db


def activate(step, item):
    step.state = "Waiting"
    step.waiting_since = utcnow()
    recipients = User.query.filter(User.is_active.is_(True), User.id != item.requester_id)
    if step.email:
        recipients = recipients.filter(func.lower(User.email) == step.email)
    elif step.duty in ADMIN:
        recipients = recipients.filter(User.role.in_(ADMIN))
    else:
        recipients = recipients.filter_by(duty=step.duty)
        if step.duty == "manager":
            recipients = (
                recipients.filter_by(department_id=item.department_id)
                if item.department_id
                else recipients.filter(db.false())
            )
    if step.duty == "manager":
        recipients = (
            recipients.filter_by(department_id=item.department_id)
            if item.department_id
            else recipients.filter(db.false())
        )
    reviewers = recipients.all()
    if not reviewers:
        notify(
            item.requester_id,
            item.id,
            f"{item.reference_no}: no eligible reviewer is available for stage {step.stage}. Contact an administrator.",
        )
        for admin in User.query.filter(
            User.is_active.is_(True), User.role.in_(ADMIN), User.id != item.requester_id
        ):
            notify(
                admin.id,
                item.id,
                f"{item.reference_no}: stage {step.stage} needs an eligible {step.email or step.duty} reviewer.",
            )
    for user in reviewers:
        notify(user.id, item.id, f"{item.reference_no} is waiting for your approval.")


def start_review(item):
    cost = item.travel_details.estimated_cost if item.travel_details else 0
    rules = ApprovalRule.query.filter_by(request_type=item.request_type, is_active=True).filter(
        ApprovalRule.minimum_cost <= (cost or 0)
    )
    stages = rules.filter_by(department_id=item.department_id).order_by(ApprovalRule.stage).all()
    if not stages and item.department_id:
        stages = rules.filter_by(department_id=None).order_by(ApprovalRule.stage).all()
    specifications = [(r.stage, r.approver_role, r.approver_email) for r in stages] or [(1, "admin", None)]
    for index, (number, duty, email) in enumerate(specifications):
        step = ReviewStep(
            request_id=item.id,
            stage=number,
            duty=duty,
            email=email.lower() if email else None,
            department_id=item.department_id,
            state="Queued",
        )
        db.session.add(step)
        if index == 0:
            activate(step, item)
    item.status = "Pending Approval"
    item.workflow_status = "Local review"


def decide(item, user, step_id, decision, comments):
    step = (
        eligible_steps(user).filter(ReviewStep.request_id == item.id, ReviewStep.id == step_id).one_or_none()
    )
    if not step:
        abort(403)
    if decision not in ("Approved", "Rejected") or (decision == "Rejected" and not comments):
        raise ValueError("Select a decision and provide a reason for rejection.")
    step.state = decision
    db.session.add(
        ApprovalHistory(
            request_id=item.id,
            stage=step.stage,
            approver_name=user.name,
            approver_email=user.email,
            decision=decision,
            comments=comments,
        )
    )
    next_step = (
        ReviewStep.query.filter_by(request_id=item.id, state="Queued").order_by(ReviewStep.stage).first()
    )
    if decision == "Approved" and next_step:
        activate(next_step, item)
    else:
        item.status = decision
        item.workflow_status = "Completed"
        if item.supplies_details:
            settle_supplies(item.supplies_details, approved=decision == "Approved")
        if decision == "Rejected":
            ReviewStep.query.filter_by(request_id=item.id, state="Queued").update({"state": "Skipped"})
    record("APPROVAL_" + decision.upper(), f"Stage {step.stage}. {comments}", item.id)
    message = f"{item.reference_no}: stage {step.stage} {decision.lower()}."
    if item.supplies_details and item.status == "Approved":
        message += " Ready for pickup."
    notify(item.requester_id, item.id, message)
