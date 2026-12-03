"""Track selected vehicles and stock committed to requests."""
from alembic import op
import sqlalchemy as sa

revision = "c531b29a42ef"
down_revision = "3704fe124115"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("vehicle_request_details") as batch:
        batch.add_column(sa.Column("vehicle_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_vehicle_request_vehicle", "vehicles", ["vehicle_id"], ["id"])
        batch.create_index("ix_vehicle_request_details_vehicle_id", ["vehicle_id"])
    with op.batch_alter_table("inventory_items") as batch:
        batch.add_column(sa.Column("reserved_quantity", sa.Integer(), nullable=False, server_default="0"))
        batch.create_check_constraint("ck_inventory_reserved", "reserved_quantity >= 0 AND reserved_quantity <= quantity_on_hand")
    op.add_column("supplies_request_details", sa.Column("holds_stock", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade():
    op.drop_column("supplies_request_details", "holds_stock")
    with op.batch_alter_table("inventory_items") as batch:
        batch.drop_constraint("ck_inventory_reserved", type_="check")
        batch.drop_column("reserved_quantity")
    with op.batch_alter_table("vehicle_request_details") as batch:
        batch.drop_index("ix_vehicle_request_details_vehicle_id")
        batch.drop_constraint("fk_vehicle_request_vehicle", type_="foreignkey")
        batch.drop_column("vehicle_id")
