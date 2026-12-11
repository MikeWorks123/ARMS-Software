from app.models import utcnow
from extensions import db


class EventTemplate(db.Model):
    __tablename__ = "event_templates"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    purpose = db.Column(db.String(1000), nullable=False)
    venue = db.Column(db.String(160))
    setup_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    teardown_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    task_titles = db.Column(db.JSON, nullable=False)
    active = db.Column(db.Boolean, nullable=False, server_default=db.true())


class ManagedEvent(db.Model):
    __tablename__ = "managed_events"
    __table_args__ = (
        db.CheckConstraint("starts_at < ends_at", name="ck_managed_events_time"),
        db.CheckConstraint("blocking_starts_at <= starts_at AND blocking_ends_at >= ends_at",
                           name="ck_managed_events_blocking_time"),
        db.CheckConstraint("setup_minutes >= 0 AND teardown_minutes >= 0 AND expected_attendance > 0",
                           name="ck_managed_events_capacity"),
        db.CheckConstraint("visibility IN ('Company', 'Private')", name="ck_managed_events_visibility"),
        db.CheckConstraint(
            "status IN ('Pending Department', 'Pending Admin', 'Revision Requested', 'Approved', "
            "'Rejected', 'Cancelled', 'Closed')", name="ck_managed_events_status",
        ),
        db.CheckConstraint(
            "budget_estimate >= 0 AND budget_approved >= 0 AND actual_cost >= 0",
            name="ck_managed_events_cost",
        ),
        db.Index(
            "ix_managed_events_venue_window", "venue_key", "status", "blocking_starts_at", "blocking_ends_at",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    reference_no = db.Column(db.String(40), nullable=False, unique=True)
    name = db.Column(db.String(180), nullable=False)
    purpose = db.Column(db.String(2000), nullable=False)
    venue = db.Column(db.String(363), nullable=False)
    venue_key = db.Column(db.String(480), nullable=False)
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id", name="fk_managed_event_venue"), index=True)
    venue_space_id = db.Column(db.Integer, db.ForeignKey("venue_spaces.id", name="fk_managed_event_venue_space"), index=True)
    venue_address = db.Column(db.String(500))
    venue_kind = db.Column(db.String(12))
    venue_confirmed_at = db.Column(db.DateTime(timezone=True))
    venue_confirmation_note = db.Column(db.String(500))
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    blocking_starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    blocking_ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    setup_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    teardown_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    expected_attendance = db.Column(db.Integer, nullable=False)
    requester_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"), nullable=False, index=True)
    department_approver_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    department_reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    template_id = db.Column(db.Integer, db.ForeignKey("event_templates.id"))
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id"), index=True)
    budget_estimate = db.Column(db.Numeric(14, 2), nullable=False, server_default="0")
    budget_approved = db.Column(db.Numeric(14, 2))
    actual_cost = db.Column(db.Numeric(14, 2))
    visibility = db.Column(db.String(12), nullable=False)
    status = db.Column(db.String(24), nullable=False, index=True)
    due_at = db.Column(db.DateTime(timezone=True))
    override_reason = db.Column(db.String(1000))
    approved_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    requester = db.relationship("User", foreign_keys=[requester_id])
    department = db.relationship("Department")
    department_approver = db.relationship("User", foreign_keys=[department_approver_id])
    assignee = db.relationship("User", foreign_keys=[assignee_id])
    cost_center = db.relationship("CostCenter")
    template = db.relationship("EventTemplate")
    registered_venue = db.relationship("Venue", foreign_keys=[venue_id])
    venue_space = db.relationship("VenueSpace", foreign_keys=[venue_space_id])
    venue_needs = db.relationship("EventVenueNeed", order_by="EventVenueNeed.id", cascade="all, delete-orphan")

    @property
    def venue_pending(self):
        return self.venue_id is not None and self.venue_confirmed_at is None


class EventVenueNeed(db.Model):
    __tablename__ = "event_venue_needs"
    __table_args__ = (
        db.UniqueConstraint("event_id", "inventory_id"),
        db.CheckConstraint("requested_quantity > 0 AND venue_limit > 0 AND venue_limit <= requested_quantity "
                           "AND (confirmed_quantity IS NULL OR (confirmed_quantity >= 0 AND confirmed_quantity <= venue_limit))",
                           name="ck_event_venue_need_quantities"),
        db.CheckConstraint("shared_confirmed_quantity IS NULL OR "
                           "(shared_confirmed_quantity >= 0 AND shared_confirmed_quantity <= confirmed_quantity)",
                           name="ck_event_venue_need_shared_quantities"),
    )
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id"), nullable=False)
    description = db.Column(db.String(180), nullable=False)
    unit = db.Column(db.String(30), nullable=False)
    requested_quantity = db.Column(db.Integer, nullable=False)
    venue_limit = db.Column(db.Integer, nullable=False)
    confirmed_quantity = db.Column(db.Integer)
    shared_confirmed_quantity = db.Column(db.Integer)
    essential = db.Column(db.Boolean, nullable=False)
    reusable = db.Column(db.Boolean, nullable=False)
    includes_paid_items = db.Column(db.Boolean, nullable=False)


class EventHistory(db.Model):
    __tablename__ = "event_history"
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    action = db.Column(db.String(50), nullable=False)
    details = db.Column(db.String(2000))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    actor = db.relationship("User")
    event = db.relationship(ManagedEvent, backref=db.backref("histories", order_by="EventHistory.id.desc()"))


class EventTask(db.Model):
    __tablename__ = "event_tasks"
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    due_at = db.Column(db.DateTime(timezone=True))
    completed_at = db.Column(db.DateTime(timezone=True))

    assignee = db.relationship("User")
    event = db.relationship(ManagedEvent, backref=db.backref("tasks", order_by="EventTask.id"))

