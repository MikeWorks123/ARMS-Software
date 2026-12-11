from extensions import db


class CustomColumn(db.Model):
    __tablename__ = "custom_columns"
    __table_args__ = (db.UniqueConstraint("collection", "label_key"),)

    id = db.Column(db.Integer, primary_key=True)
    collection = db.Column(db.String(40), nullable=False)
    label = db.Column(db.String(80), nullable=False)
    label_key = db.Column(db.String(240), nullable=False)
    kind = db.Column(db.String(24), nullable=False)
    choices = db.Column(db.JSON, nullable=False, default=list)
    active = db.Column(db.Boolean, nullable=False, server_default=db.true())


class CustomValue(db.Model):
    __tablename__ = "custom_values"

    column_id = db.Column(db.Integer, db.ForeignKey("custom_columns.id"), primary_key=True)
    record_key = db.Column(db.String(120), primary_key=True)
    value = db.Column(db.Text, nullable=False)


class CustomColumnView(db.Model):
    __tablename__ = "custom_column_views"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    collection = db.Column(db.String(40), primary_key=True)
    order_ids = db.Column(db.JSON, nullable=False, default=list)
    hidden_ids = db.Column(db.JSON, nullable=False, default=list)
