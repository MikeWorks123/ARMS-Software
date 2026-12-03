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
