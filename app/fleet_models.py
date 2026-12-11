from decimal import Decimal

from app.models import utcnow
from extensions import db


class FleetDriver(db.Model):
    __tablename__ = "fleet_drivers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    employee_no = db.Column(db.String(50), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class DriverDispatch(db.Model):
    __tablename__ = "fleet_driver_dispatches"

    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), primary_key=True)
    driver_id = db.Column(db.Integer, db.ForeignKey("fleet_drivers.id"), nullable=False, index=True)
    assigned_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    driver = db.relationship("FleetDriver")
    request = db.relationship("ServiceRequest", backref=db.backref("driver_dispatch", uselist=False))


class FleetServiceRecord(db.Model):
    __tablename__ = "fleet_service_records"
    __table_args__ = (
        db.CheckConstraint("odometer >= 0", name="fleet_service_odometer_positive"),
        db.CheckConstraint("next_odometer IS NULL OR next_odometer > odometer", name="fleet_service_next_odometer"),
        db.CheckConstraint("next_date IS NULL OR next_date > service_date", name="fleet_service_next_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    service_date = db.Column(db.Date, nullable=False)
    category = db.Column(db.String(40), nullable=False)
    odometer = db.Column(db.Integer, nullable=False)
    details = db.Column(db.String(500), nullable=False)
    next_date = db.Column(db.Date)
    next_odometer = db.Column(db.Integer)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class FleetIncident(db.Model):
    __tablename__ = "fleet_incidents"

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False, index=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), index=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    summary = db.Column(db.String(160), nullable=False)
    details = db.Column(db.String(1000), nullable=False)
    occurred_on = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    resolved_at = db.Column(db.DateTime(timezone=True))
    resolution = db.Column(db.String(500))
    request = db.relationship("ServiceRequest")


class VehicleCloseout(db.Model):
    __tablename__ = "vehicle_closeouts"

    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), primary_key=True)
    return_handover_id = db.Column(
        db.Integer, db.ForeignKey("request_handovers.id"), nullable=False, unique=True
    )
    notes = db.Column(db.String(1000))
    maintenance_required = db.Column(db.Boolean, nullable=False, server_default=db.false())
    request = db.relationship("ServiceRequest", backref=db.backref("vehicle_closeout", uselist=False))
    return_handover = db.relationship("Handover")

    @property
    def expense_total(self):
        return sum((entry.amount for entry in self.expenses), Decimal(0))

    @property
    def estimated_total(self):
        return sum((entry.estimate for entry in self.issues if entry.estimate is not None), Decimal(0))


class VehicleReturnExpense(db.Model):
    __tablename__ = "vehicle_return_expenses"
    __table_args__ = (db.CheckConstraint("amount >= 0", name="vehicle_return_expense_nonnegative"),)

    id = db.Column(db.Integer, primary_key=True)
    closeout_id = db.Column(db.Integer, db.ForeignKey("vehicle_closeouts.request_id"), nullable=False, index=True)
    category = db.Column(db.String(24), nullable=False)
    description = db.Column(db.String(250), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    closeout = db.relationship("VehicleCloseout", backref=db.backref("expenses", order_by="VehicleReturnExpense.id"))


class VehicleReturnIssue(db.Model):
    __tablename__ = "vehicle_return_issues"
    __table_args__ = (db.CheckConstraint("estimate IS NULL OR estimate >= 0", name="vehicle_return_issue_nonnegative"),)

    id = db.Column(db.Integer, primary_key=True)
    closeout_id = db.Column(db.Integer, db.ForeignKey("vehicle_closeouts.request_id"), nullable=False, index=True)
    kind = db.Column(db.String(24), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    estimate = db.Column(db.Numeric(12, 2))
    closeout = db.relationship("VehicleCloseout", backref=db.backref("issues", order_by="VehicleReturnIssue.id"))


class VehicleMaintenanceHold(db.Model):
    __tablename__ = "vehicle_maintenance_holds"
    __table_args__ = (
        db.Index(
            "uq_fleet_open_maintenance_hold", "vehicle_id", unique=True,
            sqlite_where=db.text("cleared_at IS NULL"), postgresql_where=db.text("cleared_at IS NULL"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False, index=True)
    closeout_id = db.Column(db.Integer, db.ForeignKey("vehicle_closeouts.request_id"), nullable=False, unique=True)
    opened_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    cleared_at = db.Column(db.DateTime(timezone=True))
    cleared_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    cleared_reason = db.Column(db.String(500))
    closeout = db.relationship("VehicleCloseout", backref=db.backref("hold", uselist=False))
    cleared_by = db.relationship("User")
