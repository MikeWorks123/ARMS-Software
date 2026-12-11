from app.models import utcnow
from extensions import db


class Venue(db.Model):
    __tablename__ = "venues"
    __table_args__ = (
        db.CheckConstraint("kind IN ('Internal', 'External')", name="ck_venues_kind"),
        db.CheckConstraint("capacity > 0", name="ck_venues_capacity"),
        db.CheckConstraint("setup_minutes >= 0 AND teardown_minutes >= 0", name="ck_venues_buffers"),
        db.CheckConstraint(
            "(opens_at IS NULL AND closes_at IS NULL) OR (opens_at IS NOT NULL AND closes_at IS NOT NULL AND opens_at < closes_at)",
            name="ck_venues_hours",
        ),
        db.CheckConstraint("rental_fee >= 0 AND deposit >= 0", name="ck_venues_rental"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(180), nullable=False)
    name_key = db.Column(db.String(480), nullable=False, unique=True)
    address = db.Column(db.String(500), nullable=False)
    map_url = db.Column(db.String(500))
    kind = db.Column(db.String(12), nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    setup_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    teardown_minutes = db.Column(db.Integer, nullable=False, server_default="0")
    opens_at = db.Column(db.Time)
    closes_at = db.Column(db.Time)
    accessibility = db.Column(db.String(500))
    parking_and_loading = db.Column(db.String(500))
    contact_name = db.Column(db.String(150))
    contact_email = db.Column(db.String(180))
    contact_phone = db.Column(db.String(60))
    payment_method = db.Column(db.String(30), nullable=False)
    payment_terms = db.Column(db.String(500))
    payment_account = db.deferred(db.Column(db.LargeBinary))
    rental_fee = db.Column(db.Numeric(14, 2), nullable=False, server_default="0")
    deposit = db.Column(db.Numeric(14, 2), nullable=False, server_default="0")
    balance_terms = db.Column(db.String(500))
    cancellation_terms = db.Column(db.String(500))
    active = db.Column(db.Boolean, nullable=False, server_default=db.true())
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class VenueSpace(db.Model):
    __tablename__ = "venue_spaces"
    __table_args__ = (
        db.UniqueConstraint("venue_id", "name_key", name="uq_venue_spaces_name"),
        db.CheckConstraint("capacity > 0", name="ck_venue_spaces_capacity"),
    )

    id = db.Column(db.Integer, primary_key=True)
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id"), nullable=False, index=True)
    name = db.Column(db.String(180), nullable=False)
    name_key = db.Column(db.String(480), nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    layout = db.Column(db.String(500))
    active = db.Column(db.Boolean, nullable=False, server_default=db.true())
    venue = db.relationship(Venue, backref=db.backref("spaces", order_by="VenueSpace.name"))


class VenueResource(db.Model):
    __tablename__ = "venue_resources"
    __table_args__ = (
        db.CheckConstraint("quantity > 0", name="ck_venue_resources_quantity"),
        db.CheckConstraint("extra_fee >= 0", name="ck_venue_resources_fee"),
    )

    id = db.Column(db.Integer, primary_key=True)
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id"), nullable=False, index=True)
    space_id = db.Column(db.Integer, db.ForeignKey("venue_spaces.id"), index=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id"), index=True)
    name = db.Column(db.String(180), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit = db.Column(db.String(30), nullable=False)
    included = db.Column(db.Boolean, nullable=False, server_default=db.true())
    requires_confirmation = db.Column(db.Boolean, nullable=False, server_default=db.false())
    extra_fee = db.Column(db.Numeric(14, 2), nullable=False, server_default="0")
    active = db.Column(db.Boolean, nullable=False, server_default=db.true())
    venue = db.relationship(Venue, backref=db.backref("resources", order_by="VenueResource.name"))
    space = db.relationship(VenueSpace)
    inventory_item = db.relationship("InventoryItem")


class VenueBlackout(db.Model):
    __tablename__ = "venue_blackouts"
    __table_args__ = (db.CheckConstraint("starts_at < ends_at", name="ck_venue_blackouts_window"),)

    id = db.Column(db.Integer, primary_key=True)
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id"), nullable=False, index=True)
    space_id = db.Column(db.Integer, db.ForeignKey("venue_spaces.id"), index=True)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    venue = db.relationship(Venue, backref=db.backref("blackouts", order_by="VenueBlackout.starts_at"))
    space = db.relationship(VenueSpace)


class VenueSuggestion(db.Model):
    __tablename__ = "venue_suggestions"
    __table_args__ = (
        db.CheckConstraint("status IN ('Submitted', 'Registered', 'Declined')", name="ck_venue_suggestions_status"),
    )

    id = db.Column(db.Integer, primary_key=True)
    requester_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id"))
    name = db.Column(db.String(180), nullable=False)
    address = db.Column(db.String(500), nullable=False)
    kind = db.Column(db.String(12), nullable=False)
    note = db.Column(db.String(1000))
    decision_note = db.Column(db.String(500))
    status = db.Column(db.String(24), nullable=False, server_default="Submitted", index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    reviewed_at = db.Column(db.DateTime(timezone=True))
    requester = db.relationship("User", foreign_keys=[requester_id])
    venue = db.relationship(Venue)
