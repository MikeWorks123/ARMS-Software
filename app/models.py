
from datetime import datetime, timezone
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from extensions import db, login_manager


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    session_version = db.Column(db.Integer, nullable=False, server_default="1")
    duty = db.Column(db.String(30))
    employee_no = db.Column(db.String(50), unique=True)
    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False)
    password_hash = db.Column(db.String(255))
    microsoft_oid = db.Column(db.String(150), unique=True)
    department_id = db.Column(
        db.Integer, db.ForeignKey("departments.id")
    )
    role = db.Column(db.String(30), default="requester")
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    department = db.relationship("Department")

    def get_id(self):
        return f"{self.id}:{self.session_version}"

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return bool(
            self.password_hash and
            check_password_hash(self.password_hash, password)
        )


class Department(db.Model):
    __tablename__ = "departments"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)


class ServiceRequest(db.Model):
    __tablename__ = "requests"

    id = db.Column(db.Integer, primary_key=True)
    reference_no = db.Column(db.String(40), unique=True, nullable=False)

    request_type = db.Column(db.String(30), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)

    requester_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False
    )

    department_id = db.Column(
        db.Integer, db.ForeignKey("departments.id")
    )

    status = db.Column(db.String(40), default="Draft")
    priority = db.Column(db.String(20), default="Normal")

    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id", name="fk_requests_assignee"), index=True)
    assignee = db.relationship("User", foreign_keys=[assignee_id])
    due_at = db.Column(db.DateTime(timezone=True), index=True)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", name="fk_requests_cost_center"), index=True)
    cost_center = db.relationship("CostCenter")
    budget_year = db.Column(db.Integer)
    planned_cost = db.Column(db.Numeric(14, 2))
    finance_required = db.Column(db.Boolean, nullable=False, server_default=db.false())

    power_automate_run_id = db.Column(db.String(200))
    workflow_status = db.Column(db.String(30), default="Not Started")

    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(
        db.DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    department = db.relationship("Department")
    requester = db.relationship("User", foreign_keys=[requester_id])
    vehicle_details = db.relationship(
        "VehicleRequest", uselist=False, cascade="all, delete-orphan"
    )
    travel_details = db.relationship(
        "TravelRequest", uselist=False, cascade="all, delete-orphan"
    )
    supplies_details = db.relationship(
        "SuppliesRequest", uselist=False, cascade="all, delete-orphan"
    )


class ServiceTarget(db.Model):
    __tablename__ = "service_targets"
    kind = db.Column(db.String(30), primary_key=True)
    hours = db.Column(db.Integer, nullable=False)


class VehicleRequest(db.Model):
    __tablename__ = "vehicle_request_details"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("requests.id"), unique=True
    )

    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id", name="fk_vehicle_request_vehicle"), index=True)
    vehicle = db.relationship("Vehicle")

    destination = db.Column(db.String(250), nullable=False)
    purpose = db.Column(db.Text, nullable=False)
    departure_at = db.Column(db.DateTime(timezone=True), nullable=False)
    return_at = db.Column(db.DateTime(timezone=True), nullable=False)
    passengers = db.Column(db.Integer, nullable=False)
    vehicle_type = db.Column(db.String(80))
    driver_required = db.Column(db.Boolean, default=True)


class TravelRequest(db.Model):
    __tablename__ = "travel_request_details"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("requests.id"), unique=True
    )

    destination = db.Column(db.String(250), nullable=False)
    purpose = db.Column(db.Text, nullable=False)
    departure_date = db.Column(db.Date, nullable=False)
    return_date = db.Column(db.Date, nullable=False)

    transportation = db.Column(db.String(100))
    accommodation = db.Column(db.Boolean, default=False)
    estimated_cost = db.Column(db.Numeric(12, 2), default=0)


class SuppliesRequest(db.Model):
    __tablename__ = "supplies_request_details"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("requests.id"), unique=True
    )

    holds_stock = db.Column(db.Boolean, nullable=False, server_default=db.false())
    required_date = db.Column(db.Date, nullable=False)
    justification = db.Column(db.Text)

    items = db.relationship(
        "SuppliesRequestItem",
        backref="supplies_request",
        cascade="all, delete-orphan"
    )


class InventoryItem(db.Model):
    __tablename__ = "inventory_items"
    __table_args__ = (db.CheckConstraint("reserved_quantity >= 0 AND reserved_quantity <= quantity_on_hand", name="ck_inventory_reserved"),)

    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(50), unique=True)
    name = db.Column(db.String(180), nullable=False)
    additional_details = db.Column(db.String(1000))
    unit = db.Column(db.String(30), default="pcs")
    quantity_on_hand = db.Column(db.Integer, default=0)
    reserved_quantity = db.Column(db.Integer, nullable=False, server_default="0")

    @property
    def available_quantity(self):
        return (self.quantity_on_hand or 0) - self.reserved_quantity

    reorder_level = db.Column(db.Integer, default=5)
    unit_cost = db.Column(db.Numeric(12, 2), default=0)
    is_active = db.Column(db.Boolean, default=True)


class SuppliesRequestItem(db.Model):
    __tablename__ = "supplies_request_items"

    id = db.Column(db.Integer, primary_key=True)
    supplies_request_id = db.Column(
        db.Integer,
        db.ForeignKey("supplies_request_details.id"),
        nullable=False
    )
    inventory_item_id = db.Column(
        db.Integer, db.ForeignKey("inventory_items.id")
    )
    unit_cost = db.Column(db.Numeric(12, 2))
    item_name = db.Column(db.String(180), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit = db.Column(db.String(30), default="pcs")


class ApprovalHistory(db.Model):
    __tablename__ = "approval_history"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("requests.id"), nullable=False
    )
    stage = db.Column(db.Integer, nullable=False)
    approver_name = db.Column(db.String(150))
    approver_email = db.Column(db.String(180))
    decision = db.Column(db.String(30), nullable=False)
    comments = db.Column(db.Text)
    decided_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class ApprovalRule(db.Model):
    __tablename__ = "approval_rules"

    id = db.Column(db.Integer, primary_key=True)
    request_type = db.Column(db.String(30), nullable=False)
    department_id = db.Column(
        db.Integer, db.ForeignKey("departments.id")
    )
    stage = db.Column(db.Integer, nullable=False)
    department = db.relationship("Department")
    minimum_cost = db.Column(db.Numeric(12, 2), nullable=False, server_default="0")
    approver_role = db.Column(db.String(60), nullable=False)
    approver_email = db.Column(db.String(180))
    is_active = db.Column(db.Boolean, default=True)


class RequestAttachment(db.Model):
    __tablename__ = "request_attachments"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("requests.id"), nullable=False
    )
    original_filename = db.Column(db.String(255))
    stored_filename = db.Column(db.String(255), nullable=False)
    content_type = db.Column(db.String(100))
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    uploaded_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class ActivityLog(db.Model):
    __tablename__ = "activity_logs"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    actor = db.relationship("User")
    action = db.Column(db.String(100), nullable=False)
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"))
    event_id = db.Column(db.Integer, db.ForeignKey("managed_events.id", name="fk_notification_event"))
    message = db.Column(db.String(500), nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class Vehicle(db.Model):
    __tablename__ = "vehicles"

    id = db.Column(db.Integer, primary_key=True)
    plate_number = db.Column(db.String(30), unique=True, nullable=False)
    vehicle_name = db.Column(db.String(120))
    vehicle_type = db.Column(db.String(80))
    capacity = db.Column(db.Integer)
    is_active = db.Column(db.Boolean, default=True)


class ReviewStep(db.Model):
    __tablename__ = "request_review_steps"
    __table_args__ = (db.UniqueConstraint("request_id", "stage"),)
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), nullable=False, index=True)
    stage = db.Column(db.Integer, nullable=False)
    duty = db.Column(db.String(60), nullable=False)
    email = db.Column(db.String(180))
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    state = db.Column(db.String(20), nullable=False)
    waiting_since = db.Column(db.DateTime(timezone=True))
    item = db.relationship("ServiceRequest", backref=db.backref("review_steps", order_by="ReviewStep.stage"))


class DirectMessage(db.Model):
    __tablename__ = "direct_messages"
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    read_at = db.Column(db.DateTime(timezone=True))
    sender = db.relationship("User", foreign_keys=[sender_id])
    recipient = db.relationship("User", foreign_keys=[recipient_id])


class MaintenanceWindow(db.Model):
    __tablename__ = "vehicle_maintenance_windows"
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False, index=True)
    start = db.Column(db.DateTime(timezone=True), nullable=False)
    end = db.Column(db.DateTime(timezone=True), nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    vehicle = db.relationship("Vehicle")


class Handover(db.Model):
    __tablename__ = "request_handovers"
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    person = db.Column(db.String(150), nullable=False)
    line_id = db.Column(db.Integer, db.ForeignKey("supplies_request_items.id"))
    quantity = db.Column(db.Integer)
    mileage = db.Column(db.Integer)
    condition = db.Column(db.String(500))
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    actor = db.relationship("User")
    line = db.relationship("SuppliesRequestItem")
    item = db.relationship("ServiceRequest", backref=db.backref("handovers", order_by="Handover.id"))


@login_manager.user_loader
def load_user(user_id):
    if not isinstance(user_id,str):
        return None
    key,sep,version=user_id.partition(":")
    if not key.isascii() or not key.isdecimal() or len(key)>10:
        return None
    user=db.session.get(User,int(key))
    if user and user.is_active and str(user.session_version)==(version if sep else "1"):
        return user
    return None
