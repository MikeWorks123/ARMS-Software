from app.models import utcnow
from extensions import db


class ReviewDelegation(db.Model):
    __tablename__ = "review_delegations"
    __table_args__ = (
        db.CheckConstraint("primary_id <> backup_id", name="review_delegation_distinct_users"),
        db.CheckConstraint("starts_at < ends_at", name="review_delegation_valid_period"),
    )

    id = db.Column(db.Integer, primary_key=True)
    primary_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    backup_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    revoked_at = db.Column(db.DateTime(timezone=True))

    primary = db.relationship("User", foreign_keys=[primary_id])
    backup = db.relationship("User", foreign_keys=[backup_id])


class ReviewCoverageState(db.Model):
    __tablename__ = "review_coverage_state"

    step_id = db.Column(db.Integer, db.ForeignKey("request_review_steps.id", ondelete="CASCADE"), primary_key=True)
    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    escalated_at = db.Column(db.DateTime(timezone=True))

    assignee = db.relationship("User")
    step = db.relationship("ReviewStep", backref=db.backref("coverage", uselist=False, passive_deletes=True))


class RequestComment(db.Model):
    __tablename__ = "request_comments"

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("requests.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    body = db.Column(db.Text, nullable=False)

    author = db.relationship("User")
    item = db.relationship(
        "ServiceRequest", backref=db.backref("comments", order_by="RequestComment.id", passive_deletes=True)
    )
