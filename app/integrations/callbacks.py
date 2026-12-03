import hashlib
import hmac

from flask import Blueprint, current_app, jsonify, request

from app.models import ActivityLog, ApprovalHistory, ServiceRequest
from app.requests.validation import positive_integer, text_field
from extensions import csrf, db
from app.services.stock_service import settle_supplies

callbacks = Blueprint("callbacks", __name__)


@callbacks.post("/power-automate/callback")
@csrf.exempt
def power_automate_callback():
    secret = current_app.config.get("POWER_AUTOMATE_CALLBACK_SECRET")
    signature = request.headers.get("X-RequestHub-Signature", "")
    if not secret or not signature.isascii():
        return jsonify(error="Unauthorized"), 401
    expected = hmac.new(secret.encode(), request.get_data(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return jsonify(error="Unauthorized"), 401

    data = request.get_json(silent=True, force=True)
    if not isinstance(data, dict):
        return jsonify(error="Invalid payload"), 400
    try:
        request_id = positive_integer(data.get("request_id"), "request ID")
        stage = positive_integer(data.get("stage"), "stage")
        name = text_field(data.get("approver_name"), "approver name", 150, required=False)
        email = text_field(data.get("approver_email"), "approver email", 180, required=False)
        comments = text_field(data.get("comments"), "comments", required=False)
    except ValueError:
        return jsonify(error="Invalid payload"), 400
    decision = data.get("decision")
    if decision not in ("Approved", "Rejected") or not isinstance(data.get("final_stage", False), bool):
        return jsonify(error="Invalid decision"), 400

    # Serialize decisions for the same request across PostgreSQL workers.
    item = ServiceRequest.query.filter_by(id=request_id).with_for_update().one_or_none()
    if not item:
        return jsonify(error="Request not found"), 404
    if item.review_steps:
        return jsonify(error="Request uses local review"), 409
    previous = ApprovalHistory.query.filter_by(request_id=request_id, stage=stage).first()
    if previous:
        if previous.decision == decision:
            return jsonify(success=True, request_id=request_id, status=item.status)
        return jsonify(error="Stage already processed"), 409
    if item.status != "Pending Approval":
        return jsonify(error="Request is not awaiting approval"), 409

    db.session.add(ApprovalHistory(request_id=request_id, stage=stage, approver_name=name,
                                   approver_email=email, decision=decision, comments=comments))
    if decision == "Rejected" or data.get("final_stage"):
        if item.request_type == "supplies":
            settle_supplies(item.supplies_details, approved=decision == "Approved")
        item.status = decision
        item.workflow_status = "Completed"
    else:
        item.workflow_status = "Started"
    db.session.add(ActivityLog(request_id=request_id, action="APPROVAL_" + decision.upper(),
                               details=f"Stage {stage}: {comments}"))
    db.session.commit()
    return jsonify(success=True, request_id=request_id, status=item.status)
