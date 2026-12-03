
import requests
from flask import current_app
from app.models import ApprovalRule, ApprovalHistory


def trigger_approval(item):
    url = current_app.config["POWER_AUTOMATE_URL"]

    if not url:
        raise RuntimeError("Power Automate URL is not configured.")

    rules = ApprovalRule.query.filter_by(
        request_type=item.request_type,
        department_id=item.department_id,
        is_active=True
    ).order_by(ApprovalRule.stage).all()

    if not rules:
        rules = ApprovalRule.query.filter_by(
            request_type=item.request_type,
            department_id=None,
            is_active=True
        ).order_by(ApprovalRule.stage).all()

    if not rules:
        raise RuntimeError("No approval rules configured.")

    payload = {
        "request_id": item.id,
        "reference_no": item.reference_no,
        "request_type": item.request_type,
        "title": item.title,
        "description": item.description,
        "requester": item.requester.name,
        "requester_email": item.requester.email,
        "department_id": item.department_id,
        "approval_stages": [
            {
                "stage": r.stage,
                "approver_role": r.approver_role,
                "approver_email": r.approver_email
            }
            for r in rules
        ]
    }

    response = requests.post(
        url,
        json=payload,
        headers={"Content-Type": "application/json"},
        timeout=15
    )

    response.raise_for_status()

    # Do not store the approval secret or expose the flow URL.
    item.workflow_status = "Started"
    item.status = "Pending Approval"

    from extensions import db
    db.session.commit()

    return response


