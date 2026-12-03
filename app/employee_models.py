from extensions import db


class Employee(db.Model):
    """A local projection of an employee record from the central source."""

    __tablename__ = "employees"
    __table_args__ = (
        db.CheckConstraint("length(trim(employee_id)) > 0", name="ck_employees_employee_id"),
        db.CheckConstraint("length(trim(full_name)) > 0", name="ck_employees_full_name"),
        db.CheckConstraint("length(trim(employment_status)) > 0", name="ck_employees_status"),
    )

    # Preserve the source identifier as text, including any leading zeroes.
    employee_id = db.Column(db.String(100), primary_key=True)
    full_name = db.Column(db.String(180), nullable=False)
    work_email = db.Column(db.String(254))
    department = db.Column(db.String(120), index=True)
    job_title = db.Column(db.String(150))
    # This is a source identifier, so the supervisor row may arrive later.
    supervisor_employee_id = db.Column(db.String(100))
    supervisor_name = db.Column(db.String(180))
    employment_status = db.Column(db.String(40), nullable=False, index=True)
    source_updated_at = db.Column(db.DateTime(timezone=True))
