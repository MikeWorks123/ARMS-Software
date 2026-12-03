from datetime import datetime, timedelta, timezone

import click
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from werkzeug.exceptions import NotFound

from app.models import RequestAttachment, ReviewStep, ServiceRequest, User, utcnow
from app.requests.validation import positive_integer, text_field
from app.review_support_models import RequestComment, ReviewCoverageState, ReviewDelegation
from app.services.access import ADMIN, current_reviewers, require, visible_requests, waiting_steps
from app.services.events import notify, record
from app.services.file_storage import save_attachment
from app.services.listing import paginate, search
from extensions import db

review_support = Blueprint("review_support", __name__, cli_group="review-support")
APPROVAL_DUE = timedelta(hours=48)


def request_record(request_id):
    return visible_requests(current_user).filter(ServiceRequest.id == request_id).first_or_404()


def return_to_request(item):
    return redirect(url_for("requests_bp.track_request", request_id=item.id, _anchor="request-discussion"), code=303)


@review_support.post("/requests/<int:request_id>/comments")
@login_required
def post_comment(request_id):
    item = request_record(request_id)
    try:
        body = text_field(request.form.get("body"), "a comment", 4000)
    except ValueError as exc:
        flash(str(exc), "error")
        return return_to_request(item)
    db.session.add(RequestComment(request_id=item.id, author_id=current_user.id, body=body))
    record("REQUEST_COMMENT_ADDED", "Comment posted.", item.id)
    step = waiting_steps().filter(ReviewStep.request_id == item.id).first()
    recipients = {item.requester_id}
    if step:
        recipients.update(current_reviewers(step))
    for user_id in recipients - {current_user.id}:
        notify(user_id, item.id, f"{current_user.name} commented on {item.reference_no}.")
    db.session.commit()
    flash("Comment added.", "success")
    return return_to_request(item)


@review_support.post("/requests/<int:request_id>/attachments")
@login_required
def upload_attachment(request_id):
    item = request_record(request_id)
    try:
        save_attachment(item.id, current_user.id, request.files.get("file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return return_to_request(item)
    flash("Attachment uploaded.", "success")
    return return_to_request(item)


@review_support.get("/requests/<int:request_id>/attachments/<int:attachment_id>")
@login_required
def download_attachment(request_id, attachment_id):
    item = request_record(request_id)
    document = RequestAttachment.query.filter_by(id=attachment_id, request_id=item.id).first_or_404()
    try:
        response = send_from_directory(
            current_app.config["UPLOAD_FOLDER"],
            document.stored_filename,
            mimetype="application/octet-stream",
            as_attachment=True,
            download_name=document.original_filename or "attachment",
        )
    except NotFound:
        abort(404, description="The attachment record exists but the file is unavailable.")
    response.cache_control.no_store = True
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def save_delegation(form):
    primary_id = positive_integer(form.get("primary_id"), "the primary reviewer")
    backup_id = positive_integer(form.get("backup_id"), "the backup reviewer")
    users = User.query.filter(User.id.in_({primary_id, backup_id})).order_by(User.id).with_for_update().all()
    if len(users) != 2 or not all(user.is_active for user in users):
        raise ValueError("Choose two different active users.")
    try:
        start = datetime.fromisoformat(form.get("starts_at", ""))
        end = datetime.fromisoformat(form.get("ends_at", ""))
        if start.tzinfo or end.tzinfo:
            raise ValueError
        start, end = start.replace(tzinfo=timezone.utc), end.replace(tzinfo=timezone.utc)
        if start >= end or end <= utcnow():
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise ValueError("Enter a valid UTC coverage period ending in the future.") from exc
    if ReviewDelegation.query.filter(
        ReviewDelegation.primary_id == primary_id,
        ReviewDelegation.revoked_at.is_(None),
        ReviewDelegation.starts_at < end,
        ReviewDelegation.ends_at > start,
    ).first():
        raise ValueError("The primary reviewer already has backup coverage during that period.")
    reason = text_field(form.get("reason"), "a coverage reason", 300)
    db.session.add(ReviewDelegation(primary_id=primary_id, backup_id=backup_id, starts_at=start, ends_at=end, reason=reason))
    primary = next(user for user in users if user.id == primary_id)
    backup = next(user for user in users if user.id == backup_id)
    period = f"{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M} UTC"
    record("APPROVAL_COVERAGE_ADDED", f"{primary.email} → {backup.email}. {period}. {reason}")
    notify(backup.id, None, f"You are the backup approver for {primary.name} from {period}.")


def revoke_delegation(form):
    entry = db.get_or_404(
        ReviewDelegation, positive_integer(form.get("delegation_id"), "the coverage record"), with_for_update=True
    )
    if entry.revoked_at is not None:
        raise ValueError("This coverage period has already been ended.")
    reason = text_field(form.get("reason"), "a reason for ending coverage", 300)
    entry.revoked_at = utcnow()
    record("APPROVAL_COVERAGE_ENDED", f"{entry.primary.email} → {entry.backup.email}. {reason}")
    notify(entry.backup_id, None, f"Backup approval coverage for {entry.primary.name} has ended.")


def reassign_step(form):
    request_id = positive_integer(form.get("request_id"), "the request")
    item = db.get_or_404(ServiceRequest, request_id, with_for_update=True)
    step_id = positive_integer(form.get("step_id"), "the review stage")
    step = waiting_steps().filter(ReviewStep.id == step_id, ReviewStep.request_id == item.id).one_or_none()
    if step is None:
        raise ValueError("That approval stage has already moved on.")
    assignee = db.get_or_404(User, positive_integer(form.get("assignee_id"), "an approver"))
    if not assignee.is_active or assignee.id == item.requester_id:
        raise ValueError("Choose an active approver other than the requester.")
    if step.duty == "manager" and (not step.department_id or assignee.department_id != step.department_id):
        raise ValueError("A department manager stage must stay within its department.")
    reason = text_field(form.get("reason"), "a reassignment reason", 300)
    state = db.session.get(ReviewCoverageState, step.id)
    if state is None:
        state = ReviewCoverageState(step_id=step.id)
        db.session.add(state)
    previous = state.assignee.email if state.assignee else (step.email or step.duty)
    if state.assignee_id == assignee.id:
        raise ValueError("This person is already assigned to the stage.")
    state.assignee_id = assignee.id
    record("APPROVAL_REASSIGNED", f"Stage {step.stage}. {previous} → {assignee.email}. {reason}", item.id)
    notify(assignee.id, item.id, f"{item.reference_no} has been assigned to you for approval.")
    notify(item.requester_id, item.id, f"The approver for {item.reference_no} was reassigned to {assignee.name}.")


def overdue_steps():
    return waiting_steps().filter(ReviewStep.waiting_since <= utcnow() - APPROVAL_DUE)


def escalate_overdue():
    """Notify once per waiting stage, committing in bounded batches."""
    count = 0
    while True:
        candidates = (
            overdue_steps()
            .outerjoin(ReviewCoverageState)
            .filter(ReviewCoverageState.escalated_at.is_(None))
            .with_entities(ReviewStep.id, ReviewStep.request_id)
            .order_by(ReviewStep.request_id, ReviewStep.id)
            .limit(100)
            .all()
        )
        if not candidates:
            return count
        admins = User.query.filter(User.role.in_(ADMIN), User.is_active.is_(True)).all()
        if not admins:
            return count
        for step_id, request_id in candidates:
            # Approval, reassignment and rescheduling lock the same request.
            item = db.session.get(ServiceRequest, request_id, with_for_update=True)
            if item is None:
                continue
            step = overdue_steps().filter(ReviewStep.id == step_id).one_or_none()
            if step is None:
                continue
            state = db.session.get(ReviewCoverageState, step.id)
            if state is None:
                state = ReviewCoverageState(step_id=step.id)
                db.session.add(state)
            if state.escalated_at is not None:
                continue
            state.escalated_at = utcnow()
            for admin in admins:
                notify(admin.id, item.id, f"{item.reference_no}: stage {step.stage} has been waiting at least 48 hours.")
            record("APPROVAL_ESCALATED", f"Stage {step.stage} passed the 48-hour approval target.", item.id)
            count += 1
        db.session.commit()


@review_support.route("/admin/approval-coverage", methods=["GET", "POST"])
@login_required
def coverage():
    require("admin")
    if request.method == "POST":
        action = request.form.get("action")
        if action == "escalate":
            flash(f"Escalated {escalate_overdue()} overdue approval stages.", "success")
        else:
            handlers = {"delegate": save_delegation, "revoke": revoke_delegation, "reassign": reassign_step}
            if action not in handlers:
                abort(400)
            try:
                handlers[action](request.form)
                db.session.commit()
                flash("Approval coverage updated.", "success")
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "error")
        return redirect(url_for("review_support.coverage"), code=303)

    stages = search(waiting_steps(), ServiceRequest.reference_no, ServiceRequest.title)
    if request.args.get("status") == "overdue":
        stages = stages.filter(ReviewStep.waiting_since <= utcnow() - APPROVAL_DUE)
    page = paginate(stages.order_by(ReviewStep.waiting_since, ReviewStep.id))
    people = User.query.filter_by(is_active=True).order_by(User.name, User.id).all()
    delegations = ReviewDelegation.query.order_by(ReviewDelegation.starts_at.desc()).limit(50).all()
    return render_template(
        "review_coverage.html", page=page, people=people, delegations=delegations, overdue_count=overdue_steps().count()
    )


@review_support.cli.command("escalate")
def escalate_command():
    """Notify administrators of overdue local approval stages."""
    click.echo(f"Escalated {escalate_overdue()} overdue approval stages.")
