from app.models import ServiceRequest, utcnow
from extensions import db


class CostCenter(db.Model):
    __tablename__ = "cost_centers"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=False, unique=True)
    name = db.Column(db.String(120), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"), index=True)
    department = db.relationship("Department")


class AnnualBudget(db.Model):
    __tablename__ = "annual_budgets"
    __table_args__ = (db.UniqueConstraint("cost_center_id", "year"),)
    id = db.Column(db.Integer, primary_key=True)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    limit = db.Column(db.Numeric(14, 2), nullable=False)
    center = db.relationship("CostCenter")


class TravelSettlement(db.Model):
    __tablename__ = "travel_settlements"
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), nullable=False, unique=True)
    status = db.Column(db.String(24), nullable=False)
    total = db.Column(db.Numeric(14, 2), nullable=False)
    notes = db.Column(db.String(1000))
    review_note = db.Column(db.String(1000))
    payment_reference = db.Column(db.String(100))
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    paid_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    item = db.relationship(ServiceRequest, backref=db.backref("settlement", uselist=False))


class TravelExpense(db.Model):
    __tablename__ = "travel_expenses"
    id = db.Column(db.Integer, primary_key=True)
    settlement_id = db.Column(db.Integer, db.ForeignKey("travel_settlements.id"), nullable=False, index=True)
    expense_date = db.Column(db.Date, nullable=False)
    category = db.Column(db.String(30), nullable=False)
    description = db.Column(db.String(250), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    settlement = db.relationship(TravelSettlement, backref=db.backref("expenses", cascade="all, delete-orphan",
                                                                     order_by="TravelExpense.id"))
