import base64
from io import BytesIO

from flask import Blueprint, abort, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from qrcode import QRCode
from qrcode.image.svg import SvgPathImage
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from app.event_attendance_models import EventAttendee, EventAttendanceLog, EventInvite, EventRegistration
from app.event_attendance_service import (
    ATTENDEE_STATES, INVITE_ONLY, OPEN_EMPLOYEES, add_external_attendee, attendance_counts,
    attendance_open_for_employees, attendance_ready_for_closeout, cancel_attendee, create_guest_invite,
    effective_capacity, employee_attendee, employee_register, ensure_attendance_event_change,
    finalize_attendance, guest_register, invite_digest, invite_employee, is_attendance_staff, max_registration_capacity,
    promote_waitlist, record_checkin, registration_for, registration_open, reopen_attendance, revoke_guest_invite,
    save_registration, scanned_attendee, undo_checkin,
)
from app.event_models import ManagedEvent
from app.event_workflow import local_time
from app.models import User, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import ADMIN, allowed
from app.services.listing import paginate
from extensions import db


event_attendance = Blueprint("event_attendance", __name__)


def find_event(event_id, *, lock=False):
    query = ManagedEvent.query.filter_by(id=event_id)
    if lock:
        query = query.with_for_update(of=ManagedEvent).populate_existing()
    return query.first_or_404()


def attendance_pass(attendee):
    if attendee is None or attendee.status != "Confirmed":
        return None
    qr = QRCode(border=4, box_size=5)
    qr.add_data(attendee.checkin_code)
    destination = BytesIO()
    qr.make_image(image_factory=SvgPathImage).save(destination)
    return "data:image/svg+xml;base64," + base64.b64encode(destination.getvalue()).decode("ascii")


@event_attendance.after_request
def privacy_headers(response):
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if request.endpoint == "event_attendance.guest_rsvp":
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
    return response


def _roster(event, registration=None, guest_link=None):
    settings = registration if registration is not None else registration_for(event.id)
    query = EventAttendee.query.outerjoin(User, User.id == EventAttendee.user_id).filter(EventAttendee.event_id == event.id)
    search = request.args.get("search", "").strip()[:150]
    if search:
        query = query.filter(or_(User.name.icontains(search, autoescape=True), User.email.icontains(search, autoescape=True),
                                EventAttendee.guest_name.icontains(search, autoescape=True),
                                EventAttendee.organization.icontains(search, autoescape=True)))
    status = request.args.get("status")
    if status in ATTENDEE_STATES:
        query = query.filter(EventAttendee.status == status)
    page = paginate(query.options(joinedload(EventAttendee.user), joinedload(EventAttendee.checked_in_by))
                    .order_by(EventAttendee.id))
    now = local_time(utcnow())
    may_edit = event.status == "Approved" and not (settings and settings.finalized_at)
    in_checkin_window = bool(may_edit and not event.venue_pending
                             and local_time(event.blocking_starts_at) <= now < local_time(event.blocking_ends_at))
    local_start = local_time(event.starts_at)
    invitations = ()
    if current_user.role in ADMIN:
        invitations = EventInvite.query.filter_by(event_id=event.id).options(joinedload(EventInvite.attendee)).order_by(
            EventInvite.id.desc()
        ).limit(50).all()
    history = EventAttendanceLog.query.filter_by(event_id=event.id).options(
        joinedload(EventAttendanceLog.actor), joinedload(EventAttendanceLog.attendee).joinedload(EventAttendee.user),
    ).order_by(EventAttendanceLog.id.desc()).limit(40).all()
    return render_template(
        "event_attendance_manage.html", event=event, registration=settings, counts=attendance_counts(event.id),
        mode_options=(OPEN_EMPLOYEES, INVITE_ONLY), states=ATTENDEE_STATES, page=page,
        registration_open=registration_open(event, settings), can_manage=allowed("admin"), may_edit=may_edit,
        can_configure=may_edit and now < local_start, can_correct=may_edit and now >= local_time(event.blocking_starts_at),
        can_finalize=may_edit and now >= local_time(event.ends_at), in_checkin_window=in_checkin_window,
        max_capacity=max_registration_capacity(event), capacity=effective_capacity(event, settings) if settings else None,
        deadline_default=local_start.strftime("%Y-%m-%dT%H:%M"),
        deadline_value=local_time(settings.deadline_at).strftime("%Y-%m-%dT%H:%M") if settings else "",
        invite_expiry_default=local_time(event.blocking_ends_at).strftime("%Y-%m-%dT%H:%M"),
        now=now, local_time=local_time, invitations=invitations, history=history, guest_link=guest_link,
    )


def _participant(event, form):
    attendee_id = positive_integer(form.get("attendee_id"), "participant")
    return EventAttendee.query.filter_by(event_id=event.id, id=attendee_id).first_or_404()


def _staff_action(event, settings, form):
    action = form.get("action")
    if action == "settings":
        save_registration(event, settings, current_user, form)
        return "Registration settings saved.", None
    if settings is None:
        raise ValueError("Configure registration first.")
    if action == "invite-employee":
        invite_employee(event, settings, current_user, form)
        return "Employee invited. Share the employee registration page with them.", None
    if action == "invite-guest":
        token = create_guest_invite(event, settings, current_user, form)
        return None, url_for("event_attendance.guest_rsvp", _external=True) + "#" + token
    if action == "revoke-guest":
        revoke_guest_invite(event, settings, current_user, form)
        return "Guest invitation revoked. Any confirmed seat is managed separately.", None
    if action in ("add-guest", "walk-in"):
        attendee = add_external_attendee(event, settings, current_user, form, walkin=action == "walk-in")
        return (f"{attendee.name} checked in." if action == "walk-in" else f"{attendee.name} · {attendee.status}"), None
    if action == "promote":
        promoted = promote_waitlist(event, settings, current_user.id)
        return f"Moved {promoted} waitlisted participant(s) to confirmed seats.", None
    if action == "scan":
        attendee = scanned_attendee(event.id, form.get("checkin_code"))
        record_checkin(event, settings, attendee, current_user, "QR")
        return f"{attendee.name} checked in.", None
    if action == "finalize":
        finalize_attendance(event, settings, current_user)
        return "Attendance finalized. Confirmed participants without a check-in are counted as no-shows.", None
    if action == "reopen":
        reopen_attendance(event, settings, current_user, form.get("reason"))
        return "Attendance reopened.", None
    if action not in ("cancel", "check-in", "correct-present", "undo-check-in"):
        abort(400)
    attendee = _participant(event, form)
    if action == "cancel":
        reason = text_field(form.get("reason"), "a cancellation reason", 500)
        cancel_attendee(event, settings, attendee, current_user.id, reason)
    elif action == "undo-check-in":
        undo_checkin(event, settings, attendee, current_user, form.get("reason"))
    else:
        method = "Correction" if action == "correct-present" else "Roster"
        record_checkin(event, settings, attendee, current_user, method, form.get("reason"))
    return f"Attendance updated for {attendee.name}.", None


@event_attendance.route("/events/<int:event_id>/attendance", methods=["GET", "POST"])
@login_required
def manage(event_id):
    event = find_event(event_id, lock=request.method == "POST")
    if not is_attendance_staff(event, current_user):
        abort(404)
    if request.method == "GET":
        return _roster(event)
    try:
        message, guest_link = _staff_action(event, registration_for(event_id), request.form)
        db.session.commit()
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "error")
    else:
        if guest_link is not None:
            return _roster(event, guest_link=guest_link)
        flash(message, "success")
    return redirect(url_for(".manage", event_id=event.id))


@event_attendance.route("/events/<int:event_id>/register", methods=["GET", "POST"])
@login_required
def employee_rsvp(event_id):
    event = find_event(event_id, lock=request.method == "POST")
    settings = registration_for(event_id)
    attendee = employee_attendee(event_id, current_user.id)
    may_register = attendance_open_for_employees(event, settings)
    staff = is_attendance_staff(event, current_user)
    if not settings or (attendee is None and not may_register and not staff):
        abort(404)
    opened = registration_open(event, settings)
    if request.method == "POST":
        try:
            if request.form.get("action") == "register":
                employee_register(event, settings, current_user, attendee)
            elif request.form.get("action") == "cancel" and attendee is not None:
                if not opened:
                    raise ValueError("Registration is closed. Ask the event organizer to cancel your seat.")
                cancel_attendee(event, settings, attendee, current_user.id)
            else:
                abort(400)
            db.session.commit()
            flash("Your RSVP was updated.", "success")
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
        return redirect(url_for(".employee_rsvp", event_id=event_id))
    return render_template("event_employee_rsvp.html", event=event, attendee=attendee,
                           opened=opened and (may_register or attendee is not None),
                           qr=attendance_pass(attendee) if event.status == "Approved" else None,
                           is_staff=staff, can_manage=allowed("admin"))


def _guest_page(*, error=None, status=200, **context):
    return make_response(render_template("event_guest_rsvp.html", error=error, **context), status)


@event_attendance.route("/event-invite", methods=["GET", "POST"])
def guest_rsvp():
    if request.method == "GET":
        return _guest_page()
    token = request.form.get("invite_token", "").strip()
    digest = invite_digest(token)
    invitation = EventInvite.query.filter_by(token_hash=digest).first() if digest else None
    if invitation is None:
        return _guest_page(error="This invitation is invalid, expired, or unavailable.", status=404)
    event = find_event(invitation.event_id, lock=True)
    db.session.refresh(invitation)
    settings = registration_for(event.id)
    if (invitation.revoked_at or local_time(invitation.expires_at) <= local_time(utcnow()) or
            not settings or not settings.allow_external or event.status != "Approved" or event.venue_pending):
        return _guest_page(error="This invitation is invalid, expired, or unavailable.", status=404)
    error = None
    success = None
    status = 200
    action = request.form.get("action")
    try:
        if action == "register":
            guest_register(event, settings, invitation, request.form)
        elif action == "cancel" and invitation.attendee is not None:
            if not registration_open(event, settings):
                raise ValueError("Registration is closed. Ask the event organizer to cancel your seat.")
            cancel_attendee(event, settings, invitation.attendee, None)
        elif action != "open":
            abort(400)
        if action != "open":
            db.session.commit()
            success = "Your RSVP was updated."
    except ValueError as issue:
        db.session.rollback()
        error, status = str(issue), 400
    attendee = invitation.attendee
    return _guest_page(event=event, token=token, attendee=attendee, qr=attendance_pass(attendee),
                       opened=registration_open(event, settings), error=error, success=success, status=status)
