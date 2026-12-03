from app.models import utcnow
from extensions import db


class PurchaseOrder(db.Model):
    __tablename__ = "stock_purchase_orders"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(60), unique=True, nullable=False)
    supplier = db.Column(db.String(150), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Draft")
    expected_on = db.Column(db.Date)
    notes = db.Column(db.String(500))
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    lines = db.relationship("PurchaseLine", back_populates="order", order_by="PurchaseLine.id")


class PurchaseLine(db.Model):
    __tablename__ = "stock_purchase_lines"
    __table_args__ = (
        db.UniqueConstraint("order_id", "inventory_id", name="uq_stock_purchase_item"),
        db.CheckConstraint(
            "quantity > 0 AND received >= 0 AND received <= quantity", name="ck_stock_purchase_received"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("stock_purchase_orders.id"), nullable=False, index=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id"), nullable=False, index=True)
    unit = db.Column(db.String(30), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    received = db.Column(db.Integer, nullable=False, default=0)
    order = db.relationship("PurchaseOrder", back_populates="lines")
    item = db.relationship("InventoryItem")


class StockMovement(db.Model):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory_items.id"), nullable=False, index=True)
    supply_request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("stock_purchase_orders.id"), index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    kind = db.Column(db.String(30), nullable=False)
    on_hand_before = db.Column(db.Integer, nullable=False)
    on_hand_after = db.Column(db.Integer, nullable=False)
    reserved_before = db.Column(db.Integer, nullable=False)
    reserved_after = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    item = db.relationship("InventoryItem")
    order = db.relationship("PurchaseOrder")
    actor = db.relationship("User")
