import requests
from flask import current_app
from sqlalchemy import update

from app.models import ApprovalRule, ServiceRequest
from extensions import db


def trigger_approval(item):
    url = current_app.config.get("POWER_AUTOMATE_URL")
    rules = ApprovalRule.query.filter_by(request_type=item.request_type, is_active=True)
    stages = rules.filter_by(department_id=item.department_id).order_by(ApprovalRule.stage).all()
    if not stages and item.department_id is not None:
        stages = rules.filter_by(department_id=None).order_by(ApprovalRule.stage).all()
    if not url or not current_app.config.get("POWER_AUTOMATE_CALLBACK_SECRET") or not stages:
        item.workflow_status = "Trigger Failed"
        db.session.commit()
        raise ValueError("Configure the flow URL, callback secret and approval rules.")
    request_id = item.id
    payload = {
        "request_id": request_id, "reference_no": item.reference_no,
        "request_type": item.request_type, "title": item.title, "description": item.description,
        "requester": item.requester.name, "requester_email": item.requester.email,
        "department_id": item.department_id,
        "approval_stages": [
            {"stage": r.stage, "approver_role": r.approver_role, "approver_email": r.approver_email}
            for r in stages
        ],
    }
    # A callback can arrive before the outbound HTTP request returns.
    item.workflow_status = "Starting"
    item.status = "Pending Approval"
    db.session.commit()
    try:
        response = requests.post(url, json=payload, timeout=15)
        response.raise_for_status()
    except requests.RequestException:
        # A timeout is ambiguous. Keep accepting an authenticated late callback.
        set_dispatch_result(request_id, "Trigger Failed")
        raise
    set_dispatch_result(request_id, "Started")
    return response


def set_dispatch_result(request_id, status):
    db.session.execute(update(ServiceRequest).where(
        ServiceRequest.id == request_id, ServiceRequest.workflow_status == "Starting",
    ).values(workflow_status=status))
    db.session.commit()
