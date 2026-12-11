import hashlib
import re
import secrets
from datetime import datetime, timezone

from flask import abort
from sqlalchemy import func, select

from app.event_attendance_models import EventAttendee, EventAttendanceLog, EventInvite, EventRegistration
from app.event_workflow import local_time
from app.models import User, utcnow
from app.requests.validation import positive_integer, text_field
from app.services.access import ADMIN
from extensions import db


OPEN_EMPLOYEES = "Open employees"
INVITE_ONLY = "Invite only"
ATTENDEE_STATES = ("Invited", "Confirmed", "Waitlisted", "Cancelled")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
CODE_PATTERN = re.compile(r"[0-9]{16}")


def is_attendance_staff(event, user):
    return bool(user.is_authenticated and user.is_active
                and (user.role in ADMIN or user.id in (event.requester_id, event.assignee_id)))


def registration_for(event_id):
    return db.session.get(EventRegistration, event_id)


def registration_open(event, registration):
    return bool(registration and registration.accepting and registration.finalized_at is None
                and event.status == "Approved" and not event.venue_pending
                and local_time(registration.deadline_at) > local_time(utcnow())
                and local_time(event.starts_at) > local_time(utcnow()))


def attendance_open_for_employees(event, registration=None):
    settings = registration if registration is not None else registration_for(event.id)
    return bool(event.visibility == "Company" and settings and settings.mode == OPEN_EMPLOYEES
                and registration_open(event, settings))


def employee_attendee(event_id, user_id):
    return EventAttendee.query.filter_by(event_id=event_id, user_id=user_id).first()


def max_registration_capacity(event):
    capacities = []
    if event.registered_venue is not None:
        capacities.append(event.registered_venue.capacity)
    if event.venue_space is not None:
        capacities.append(event.venue_space.capacity)
    return min(capacities, default=event.expected_attendance)


def attendance_counts(event_id):
    settings = registration_for(event_id)
    rows = db.session.execute(select(
        EventAttendee.status, EventAttendee.user_id.is_not(None),
        func.count(EventAttendee.id), func.count(EventAttendee.checked_in_at),
    ).where(EventAttendee.event_id == event_id).group_by(EventAttendee.status, EventAttendee.user_id.is_not(None))).all()
    counts = dict(registered=0, present=0, no_show=0, cancelled=0, waitlisted=0, invited=0, internal_registered=0,
                  external_registered=0, internal_present=0, external_present=0, configured=settings is not None,
                  finalized=bool(settings and settings.finalized_at))
    for status, internal, total, present in rows:
        category = "internal" if internal else "external"
        if status == "Confirmed":
            counts["registered"] += total
            counts["present"] += present
            counts[f"{category}_registered"] += total
            counts[f"{category}_present"] += present
        else:
            counts[status.lower()] += total
    if counts["finalized"]:
        counts["no_show"] = counts["registered"] - counts["present"]
    return counts


def attendance_ready_for_closeout(event):
    settings = registration_for(event.id)
    if settings and not settings.finalized_at:
        raise ValueError("Finalize the attendance roster before closing this event.")


def ensure_attendance_event_change(event, new_values=None):
    settings = registration_for(event.id)
    if settings is None:
        return
    if settings.finalized_at:
        raise ValueError("Reopen attendance before revising the event.")
    if new_values is None:
        return
    if new_values.get("visibility") == "Private" and settings.mode == OPEN_EMPLOYEES:
        raise ValueError("Switch registration to Invite only before making the event private.")
    moved = (local_time(event.starts_at) != local_time(new_values["starts_at"])
             or local_time(event.ends_at) != local_time(new_values["ends_at"])
             or event.venue_id != new_values["venue_id"]
             or event.venue_space_id != new_values["venue_space_id"])
    if not moved:
        return
    if EventAttendee.query.filter(EventAttendee.event_id == event.id, EventAttendee.checked_in_at.is_not(None)).first():
        raise ValueError("An event with checked-in participants cannot be rescheduled.")
    if EventAttendee.query.filter(EventAttendee.event_id == event.id, EventAttendee.status.in_(("Confirmed", "Waitlisted"))).first():
        raise ValueError("Cancel active seats and waitlist entries before moving this event.")
    if EventInvite.query.filter(EventInvite.event_id == event.id, EventInvite.revoked_at.is_(None),
                               EventInvite.expires_at > utcnow()).first():
        raise ValueError("Revoke outstanding guest invitation links before moving this event.")
    if local_time(settings.deadline_at) > local_time(new_values["starts_at"]):
        raise ValueError("Move the registration deadline before the new event start.")


def _log(event, actor_id, action, attendee=None, note=None):
    if attendee is not None and attendee.id is None:
        db.session.flush()
    db.session.add(EventAttendanceLog(event_id=event.id, attendee_id=attendee.id if attendee else None,
                                    actor_id=actor_id, action=action, note=note))


def _editable(event, registration):
    if event.status != "Approved":
        raise ValueError("Attendance changes are available for approved events only.")
    if registration and registration.finalized_at:
        raise ValueError("Attendance is finalized. Ask Admin to reopen the roster before changing it.")


def effective_capacity(event, registration):
    return min(registration.capacity, max_registration_capacity(event))


def _seat_count(event_id, excluding_id=None):
    query = EventAttendee.query.filter_by(event_id=event_id, status="Confirmed")
    if excluding_id is not None:
        query = query.filter(EventAttendee.id != excluding_id)
    return query.count()


def _staff_checkin_window(event, registration):
    _editable(event, registration)
    if event.venue_pending:
        raise ValueError("Confirm the venue before checking in participants.")
    now = local_time(utcnow())
    if not local_time(event.blocking_starts_at) <= now < local_time(event.blocking_ends_at):
        raise ValueError("Check-in runs from setup through teardown. Use an attendance correction for a missed check-in.")


def _datetime(value, label, zone):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None or "T" not in value:
            raise ValueError
        return parsed.replace(tzinfo=zone).astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"Enter a valid Manila date and time for {label}.") from None


def save_registration(event, current, actor, form):
    _editable(event, current)
    if local_time(event.starts_at) <= local_time(utcnow()):
        raise ValueError("Registration settings can only be changed before the event starts.")
    mode = form.get("mode")
    if mode not in (OPEN_EMPLOYEES, INVITE_ONLY):
        raise ValueError("Choose Open employees or Invite only.")
    if mode == OPEN_EMPLOYEES and event.visibility != "Company":
        raise ValueError("Private events must use Invite only registration.")
    capacity = positive_integer(form.get("capacity"), "registration capacity")
    maximum = max_registration_capacity(event)
    if capacity > maximum:
        raise ValueError(f"Registration capacity cannot exceed this venue's maximum of {maximum}.")
    if capacity < _seat_count(event.id):
        raise ValueError("Registration capacity cannot be lower than the number of confirmed seats.")
    deadline = _datetime(form.get("deadline_at"), "registration deadline", local_time(event.starts_at).tzinfo)
    if local_time(deadline) > local_time(event.starts_at):
        raise ValueError("The registration deadline cannot be after the event starts.")
    if current is None:
        current = EventRegistration(event_id=event.id, allow_external=False)
        db.session.add(current)
    current.mode = mode
    current.capacity = capacity
    current.deadline_at = deadline
    current.accepting = form.get("accepting") == "on"
    if actor.role in ADMIN:
        current.allow_external = form.get("allow_external") == "on"
    _log(event, actor.id, "registration_settings")
    _promote(event, current, actor.id)
    return current


def _new_attendee(event, **identity):
    for _attempt in range(8):
        code = f"{secrets.randbelow(10**16):016d}"
        if not EventAttendee.query.filter_by(event_id=event.id, checkin_code=code).first():
            attendee = EventAttendee(event_id=event.id, checkin_code=code, **identity)
            db.session.add(attendee)
            return attendee
    raise ValueError("A check-in code could not be assigned. Try again.")


def _admit(event, registration, attendee, actor_id):
    seats = _seat_count(event.id, attendee.id)
    attendee.status = "Confirmed" if seats < effective_capacity(event, registration) else "Waitlisted"
    attendee.requested_at = utcnow()
    _log(event, actor_id, "rsvp_confirmed" if attendee.status == "Confirmed" else "rsvp_waitlisted", attendee)
    return attendee


def _promote(event, registration, actor_id, *, manual=False):
    if not manual and not registration_open(event, registration):
        return 0
    free = effective_capacity(event, registration) - _seat_count(event.id)
    if free <= 0:
        return 0
    waiting = EventAttendee.query.filter_by(event_id=event.id, status="Waitlisted").order_by(
        EventAttendee.requested_at, EventAttendee.id
    ).limit(free).all()
    for attendee in waiting:
        attendee.status = "Confirmed"
        _log(event, actor_id, "waitlist_promoted", attendee)
    return len(waiting)


def promote_waitlist(event, registration, actor_id):
    _editable(event, registration)
    if event.venue_pending or local_time(event.blocking_ends_at) <= local_time(utcnow()):
        raise ValueError("The event is unavailable for waitlist promotion.")
    return _promote(event, registration, actor_id, manual=True)


def invite_employee(event, registration, actor, form):
    _editable(event, registration)
    if not registration_open(event, registration):
        raise ValueError("Open registration before inviting participants.")
    email = text_field(form.get("employee_email"), "the employee's company email", 180).casefold()
    users = User.query.filter(User.is_active.is_(True), func.lower(User.email) == email).limit(2).all()
    if len(users) != 1:
        raise ValueError("Enter the company email of an active RequestHub user.")
    attendee = employee_attendee(event.id, users[0].id)
    if attendee:
        raise ValueError("This employee already has an invitation or RSVP for the event.")
    attendee = _new_attendee(event, user_id=users[0].id, status="Invited")
    _log(event, actor.id, "employee_invited", attendee)
    return attendee


def employee_register(event, registration, user, attendee):
    _editable(event, registration)
    if not registration_open(event, registration):
        raise ValueError("Registration is closed.")
    if attendee is None:
        if not attendance_open_for_employees(event, registration):
            abort(404)
        attendee = _new_attendee(event, user_id=user.id, status="Invited")
    if attendee.status in ("Confirmed", "Waitlisted"):
        raise ValueError("You already have an RSVP for this event.")
    return _admit(event, registration, attendee, user.id)


def cancel_attendee(event, registration, attendee, actor_id, reason=None):
    _editable(event, registration)
    if attendee.checked_in_at:
        raise ValueError("Correct the check-in before cancelling this attendee.")
    if attendee.status == "Cancelled":
        raise ValueError("This RSVP is already cancelled.")
    attendee.status = "Cancelled"
    _log(event, actor_id, "rsvp_cancelled", attendee, reason)
    _promote(event, registration, actor_id)


def invite_digest(token):
    if TOKEN_PATTERN.fullmatch(token or "") is None:
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def create_guest_invite(event, registration, actor, form):
    if actor.role not in ADMIN:
        abort(403)
    _editable(event, registration)
    if not registration.allow_external or not registration_open(event, registration):
        raise ValueError("Enable guest invitations and open registration first.")
    label = text_field(form.get("label"), "an invitation reference", 100)
    expires = _datetime(form.get("expires_at"), "invitation expiry", local_time(event.starts_at).tzinfo)
    if not local_time(utcnow()) < local_time(expires) <= local_time(event.blocking_ends_at):
        raise ValueError("Choose an invitation expiry between now and the end of teardown.")
    token = secrets.token_urlsafe(32)
    db.session.add(EventInvite(event_id=event.id, token_hash=invite_digest(token), label=label,
                              created_by_id=actor.id, expires_at=expires))
    _log(event, actor.id, "guest_link_created")
    return token


def revoke_guest_invite(event, registration, actor, form):
    if actor.role not in ADMIN:
        abort(403)
    _editable(event, registration)
    invitation_id = positive_integer(form.get("invite_id"), "guest invitation")
    invitation = EventInvite.query.filter_by(id=invitation_id, event_id=event.id).first_or_404()
    if invitation.revoked_at:
        raise ValueError("This guest invitation is already revoked.")
    invitation.revoked_at = utcnow()
    _log(event, actor.id, "guest_link_revoked", invitation.attendee)


def _guest_identity(form):
    return dict(guest_name=text_field(form.get("guest_name"), "the participant's name", 150),
                organization=text_field(form.get("organization"), "organization", 150, required=False) or None)


def guest_register(event, registration, invitation, form):
    _editable(event, registration)
    if not registration.allow_external or not registration_open(event, registration):
        raise ValueError("Registration is closed.")
    attendee = invitation.attendee
    if attendee is not None:
        if attendee.status in ("Confirmed", "Waitlisted"):
            raise ValueError("This invitation already has an RSVP.")
    else:
        attendee = _new_attendee(event, status="Invited", **_guest_identity(form))
        invitation.attendee = attendee
    return _admit(event, registration, attendee, None)


def add_external_attendee(event, registration, actor, form, *, walkin=False):
    _editable(event, registration)
    if not registration.allow_external:
        raise ValueError("Ask Admin to enable guest registration for this event.")
    if walkin:
        _staff_checkin_window(event, registration)
        if _seat_count(event.id) >= effective_capacity(event, registration):
            raise ValueError("This event is at capacity. Release a seat before accepting a walk-in.")
    elif not registration_open(event, registration):
        raise ValueError("Registration is closed. Add a walk-in during the check-in window.")
    attendee = _new_attendee(event, status="Invited", **_guest_identity(form))
    attendee = _admit(event, registration, attendee, actor.id)
    if walkin:
        record_checkin(event, registration, attendee, actor, "Roster")
    return attendee


def record_checkin(event, registration, attendee, actor, method, reason=None):
    _editable(event, registration)
    if event.venue_pending:
        raise ValueError("Confirm the venue before recording attendance.")
    if attendee.status != "Confirmed":
        raise ValueError("Only confirmed participants can check in.")
    if attendee.checked_in_at:
        raise ValueError("This participant is already checked in.")
    if method == "Correction":
        if local_time(utcnow()) < local_time(event.blocking_starts_at):
            raise ValueError("Attendance cannot be corrected before event setup begins.")
        reason = text_field(reason, "a correction reason", 500)
    else:
        _staff_checkin_window(event, registration)
    attendee.checked_in_at = utcnow()
    attendee.checked_in_by_id = actor.id
    attendee.checkin_method = method
    _log(event, actor.id, "checkin_corrected" if method == "Correction" else "checked_in", attendee, reason)


def scanned_attendee(event_id, value):
    code = (value or "").strip()
    if CODE_PATTERN.fullmatch(code) is None:
        raise ValueError("Scan the QR code or enter the 16-digit attendance code.")
    attendee = EventAttendee.query.filter_by(event_id=event_id, checkin_code=code).first()
    if attendee is None:
        raise ValueError("This attendance code does not match the event roster.")
    return attendee


def undo_checkin(event, registration, attendee, actor, reason):
    _editable(event, registration)
    if not attendee.checked_in_at:
        raise ValueError("This participant is not checked in.")
    reason = text_field(reason, "a correction reason", 500)
    attendee.checked_in_at = attendee.checked_in_by_id = attendee.checkin_method = None
    _log(event, actor.id, "checkin_removed", attendee, reason)


def finalize_attendance(event, registration, actor):
    _editable(event, registration)
    if local_time(event.ends_at) > local_time(utcnow()):
        raise ValueError("Attendance can only be finalized after the event ends.")
    registration.finalized_at = utcnow()
    registration.finalized_by_id = actor.id
    _log(event, actor.id, "attendance_finalized")


def reopen_attendance(event, registration, actor, reason):
    if actor.role not in ADMIN:
        abort(403)
    if event.status != "Approved" or not registration.finalized_at:
        raise ValueError("Only finalized attendance on an approved event can be reopened.")
    reason = text_field(reason, "a reason for reopening attendance", 500)
    registration.finalized_at = registration.finalized_by_id = None
    _log(event, actor.id, "attendance_reopened", note=reason)
