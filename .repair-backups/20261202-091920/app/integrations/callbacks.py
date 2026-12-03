
import hashlib
import hmac
import json

from flask import Blueprint, request, jsonify, current_app
from extensions import db, csrf

from app.models import (
    ServiceRequest, ApprovalHistory, ActivityLog
)

callbacks = Blueprint("callbacks", __name__)


@callbacks.route("/power-automate/callback", methods=["POST"])
@csrf.exempt
def power_automate_callback():
    secret = current_app.config[
        "POWER_AUTOMATE_CALLBACK_SECRET"
    ]

    signature = request.headers.get("X-RequestHub-Signature", "")
    body = request.get_data()

    expected = hmac.new(
        secret.encode(),
        body,
        hashlib.sha256
    ).hexdigest()

    if not secret or not hmac.compare_digest(signature, expected):
        return jsonify({"error": "Unauthorized"}), 401

    try:
        data = json.loads(body)
        request_id = int(data["request_id"])
        stage = int(data["stage"])
        decision = data["decision"]
    except (ValueError, TypeError, KeyError):
        return jsonify({"error": "Invalid payload"}), 400

    if decision not in ("Approved", "Rejected"):
        return jsonify({"error": "Invalid decision"}), 400

    item = db.session.get(ServiceRequest, request_id)

    if not item:
        return jsonify({"error": "Request not found"}), 404

    # The request must still be awaiting approval.
    if item.status != "Pending Approval":
        return jsonify({"error": "Request is not awaiting approval"}), 409

    existing = ApprovalHistory.query.filter_by(
        request_id=request_id,
        stage=stage
    ).first()

    if existing:
        return jsonify({"error": "Stage already processed"}), 409

    history = ApprovalHistory(
        request_id=request_id,
        stage=stage,
        approver_name=data.get("approver_name"),
        approver_email=data.get("approver_email"),
        decision=decision,
        comments=data.get("comments")
    )

    db.session.add(history)

    if decision == "Rejected":
        item.status = "Rejected"
        item.workflow_status = "Completed"
    elif data.get("final_stage") is True:
        item.status = "Approved"
        item.workflow_status = "Completed"

    db.session.add(ActivityLog(
        request_id=request_id,
        action="APPROVAL_" + decision.upper(),
        details=f"Stage {stage}: {data.get('comments', '')}"
    ))

    db.session.commit()

    return jsonify({
        "success": True,
        "request_id": request_id,
        "status": item.status
    }), 200
