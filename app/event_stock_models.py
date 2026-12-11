from app.models import utcnow
from extensions import db


class EventInventoryLine(db.Model):
    __tablename__ = "event_inventory_lines"
    __table_args__ = (
        db.CheckConstraint(
            "quantity > 0 AND reserved >= 0 AND issued >= 0 AND reserved + issued <= quantity "
            "AND returned >= 0 AND written_off >= 0 AND returned + written_off <= issued",
            name="ck_event_inventory_quantities",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id"), index=True)
    description = db.Column(db.String(180), nullable=False)
    unit = db.Column(db.String(30))
    quantity = db.Column(db.Integer, nullable=False)
    essential = db.Column(db.Boolean, nullable=False, default=False)
    reusable = db.Column(db.Boolean, nullable=False, default=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    catalog_requested = db.Column(db.Boolean, nullable=False, default=False)
    reserved = db.Column(db.Integer, nullable=False, default=0)
    issued = db.Column(db.Integer, nullable=False, default=0)
    returned = db.Column(db.Integer, nullable=False, default=0)
    written_off = db.Column(db.Integer, nullable=False, default=0)
    event = db.relationship("ManagedEvent", backref=db.backref("inventory_lines", order_by="EventInventoryLine.id"))
    item = db.relationship("InventoryItem")
    wishlist = db.relationship("EventWishlist", uselist=False, back_populates="line")

    @property
    def remaining(self):
        return self.quantity - self.reserved - self.issued

    @property
    def outstanding(self):
        return self.issued - self.returned - self.written_off if self.reusable else 0


class EventWishlist(db.Model):
    __tablename__ = "event_wishlist"

    id = db.Column(db.Integer, primary_key=True)
    line_id = db.Column(db.Integer, db.ForeignKey("event_inventory_lines.id"), nullable=False, unique=True)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey("stock_purchase_orders.id"))
    quantity = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="Pending Manager")
    expected_on = db.Column(db.Date)
    note = db.Column(db.String(500))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    line = db.relationship("EventInventoryLine", back_populates="wishlist")
    purchase_order = db.relationship("PurchaseOrder")