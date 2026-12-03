"""Create the read-only employee directory."""

from alembic import op
import sqlalchemy as sa

revision = "3e41c8bf7260"
down_revision = "9bb47a6d315c"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "employees",
        sa.Column("employee_id", sa.String(100), nullable=False),
        sa.Column("full_name", sa.String(180), nullable=False),
        sa.Column("work_email", sa.String(254)),
        sa.Column("department", sa.String(120)),
        sa.Column("job_title", sa.String(150)),
        sa.Column("supervisor_employee_id", sa.String(100)),
        sa.Column("supervisor_name", sa.String(180)),
        sa.Column("employment_status", sa.String(40), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("employee_id"),
        sa.CheckConstraint("length(trim(employee_id)) > 0", name="ck_employees_employee_id"),
        sa.CheckConstraint("length(trim(full_name)) > 0", name="ck_employees_full_name"),
        sa.CheckConstraint("length(trim(employment_status)) > 0", name="ck_employees_status"),
    )
    op.create_index("ix_employees_department", "employees", ["department"])
    op.create_index("ix_employees_employment_status", "employees", ["employment_status"])


def downgrade():
    op.drop_table("employees")
