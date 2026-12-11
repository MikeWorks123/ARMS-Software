from app.models import utcnow
from extensions import db


class EventBudgetVersion(db.Model):
    __tablename__ = "event_budget_versions"
    __table_args__ = (
        db.UniqueConstraint("event_id", "number", name="uq_event_budget_number"),
        db.CheckConstraint(
            "status IN ('Draft', 'Submitted', 'Returned', 'Approved', 'Withdrawn')",
            name="ck_event_budget_version_status",
        ),
        db.CheckConstraint("number > 0 AND total >= 0", name="ck_event_budget_version_total"),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    number = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="Draft")
    total = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    change_reason = db.Column(db.String(1000))
    review_note = db.Column(db.String(1000))
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    submitted_at = db.Column(db.DateTime(timezone=True))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    lines = db.relationship("EventBudgetLine", back_populates="version", cascade="all, delete-orphan",
                            order_by="EventBudgetLine.id")
    creator = db.relationship("User", foreign_keys=[creator_id])
    submitter = db.relationship("User", foreign_keys=[submitted_by_id])
    reviewer = db.relationship("User", foreign_keys=[reviewed_by_id])

    @property
    def version(self):
        return self.number


class EventBudgetLine(db.Model):
    __tablename__ = "event_budget_lines"
    __table_args__ = (
        db.CheckConstraint("quantity > 0 AND unit_cost >= 0 AND amount >= 0", name="ck_event_budget_line_amount"),
    )

    id = db.Column(db.Integer, primary_key=True)
    version_id = db.Column(db.Integer, db.ForeignKey("event_budget_versions.id"), nullable=False, index=True)
    phase = db.Column(db.String(16), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.String(250), nullable=False)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id"), index=True)
    quantity = db.Column(db.Numeric(12, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(14, 2), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    needed_on = db.Column(db.Date)
    version = db.relationship(EventBudgetVersion, back_populates="lines")
    cost_center = db.relationship("CostCenter")


class EventExpense(db.Model):
    __tablename__ = "event_expenses"
    __table_args__ = (
        db.UniqueConstraint("event_id", "invoice_key", name="uq_event_expense_invoice"),
        db.CheckConstraint(
            "status IN ('Draft', 'Committed', 'Submitted', 'Returned', 'Verified', 'Paid', 'Voided')",
            name="ck_event_expense_status",
        ),
        db.CheckConstraint(
            "quantity > 0 AND unit_cost >= 0 AND amount > 0 AND committed_amount >= 0 "
            "AND deposit_paid >= 0 AND deposit_paid <= amount",
            name="ck_event_expense_amounts",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id"), nullable=False, index=True)
    phase = db.Column(db.String(16), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.String(250), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="Draft", index=True)
    budget_line_id = db.Column(db.Integer, db.ForeignKey("event_budget_lines.id"), index=True)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id"), index=True)
    source_type = db.Column(db.String(20), nullable=False)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey("stock_purchase_orders.id"))
    inventory_line_id = db.Column(db.Integer, db.ForeignKey("event_inventory_lines.id"))
    venue_id = db.Column(db.Integer, db.ForeignKey("venues.id"))
    vendor = db.Column(db.String(180))
    reference = db.Column(db.String(120))
    invoice_key = db.Column(db.String(500))
    incurred_on = db.Column(db.Date, nullable=False)
    quantity = db.Column(db.Numeric(12, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(14, 2), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    committed_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    deposit_paid = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    deposit_reference = db.Column(db.String(120))
    variance_reason = db.Column(db.String(1000))
    review_note = db.Column(db.String(1000))
    payment_reference = db.Column(db.String(120))
    paid_on = db.Column(db.Date)
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    paid_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    submitted_at = db.Column(db.DateTime(timezone=True))
    reviewed_at = db.Column(db.DateTime(timezone=True))

    budget_line = db.relationship(EventBudgetLine)
    cost_center = db.relationship("CostCenter")
    purchase_order = db.relationship("PurchaseOrder")
    inventory_line = db.relationship("EventInventoryLine")
    venue = db.relationship("Venue")
    creator = db.relationship("User", foreign_keys=[creator_id])
    submitter = db.relationship("User", foreign_keys=[submitted_by_id])
    reviewer = db.relationship("User", foreign_keys=[reviewed_by_id])
    payer = db.relationship("User", foreign_keys=[paid_by_id])
    receipts = db.relationship("EventExpenseReceipt", back_populates="expense", order_by="EventExpenseReceipt.id")

    @property
    def unpaid_balance(self):
        return 0 if self.status == "Paid" else self.amount - self.deposit_paid


class EventExpenseReceipt(db.Model):
    __tablename__ = "event_expense_receipts"
    __table_args__ = (
        db.CheckConstraint("byte_size > 0", name="ck_event_expense_receipt_size"),
    )

    id = db.Column(db.Integer, primary_key=True)
    expense_id = db.Column(db.Integer, db.ForeignKey("event_expenses.id"), nullable=False, index=True)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False, unique=True)
    byte_size = db.Column(db.Integer, nullable=False)
    content_type = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    expense = db.relationship(EventExpense, back_populates="receipts")
    uploaded_by = db.relationship("User")
