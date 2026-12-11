from app.models import utcnow
from extensions import db


class EventRegistration(db.Model):
    __tablename__ = "event_registration"
    __table_args__ = (
        db.CheckConstraint("capacity > 0", name="ck_event_registration_capacity"),
        db.CheckConstraint("mode IN ('Open employees', 'Invite only')", name="ck_event_registration_mode"),
    )

    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), primary_key=True)
    mode = db.Column(db.String(24), nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    deadline_at = db.Column(db.DateTime(timezone=True), nullable=False)
    accepting = db.Column(db.Boolean, nullable=False, server_default=db.true())
    allow_external = db.Column(db.Boolean, nullable=False, server_default=db.false())
    finalized_at = db.Column(db.DateTime(timezone=True))
    finalized_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class EventAttendee(db.Model):
    __tablename__ = "event_attendees"
    __table_args__ = (
        db.UniqueConstraint("event_id", "user_id"),
        db.UniqueConstraint("event_id", "checkin_code"),
        db.Index("ix_event_attendee_status", "event_id", "status"),
        db.CheckConstraint("status IN ('Invited', 'Confirmed', 'Waitlisted', 'Cancelled')", name="ck_event_attendee_status"),
        db.CheckConstraint("(user_id IS NULL AND guest_name IS NOT NULL) OR "
                           "(user_id IS NOT NULL AND guest_name IS NULL)", name="ck_event_attendee_identity"),
        db.CheckConstraint("checked_in_at IS NULL OR status = 'Confirmed'", name="ck_event_attendee_checkin"),
        db.CheckConstraint("checkin_method IS NULL OR checkin_method IN ('QR', 'Roster', 'Correction')",
                           name="ck_event_attendee_checkin_method"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    guest_name = db.Column(db.String(150))
    organization = db.Column(db.String(150))
    status = db.Column(db.String(16), nullable=False)
    checkin_code = db.Column(db.String(16), nullable=False)
    requested_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    checked_in_at = db.Column(db.DateTime(timezone=True))
    checked_in_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    checkin_method = db.Column(db.String(12))
    user = db.relationship("User", foreign_keys=[user_id])
    checked_in_by = db.relationship("User", foreign_keys=[checked_in_by_id])

    @property
    def name(self):
        return self.user.name if self.user is not None else self.guest_name

    @property
    def participant_type(self):
        return "Employee" if self.user_id is not None else "Guest"


class EventInvite(db.Model):
    __tablename__ = "event_invites"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    attendee_id = db.Column(db.Integer, db.ForeignKey("event_attendees.id"), unique=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    label = db.Column(db.String(100), nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    revoked_at = db.Column(db.DateTime(timezone=True))
    attendee = db.relationship("EventAttendee")


class EventAttendanceLog(db.Model):
    __tablename__ = "event_attendance_log"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    attendee_id = db.Column(db.Integer, db.ForeignKey("event_attendees.id"))
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(50), nullable=False)
    note = db.Column(db.String(500))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    actor = db.relationship("User")
    attendee = db.relationship("EventAttendee")
