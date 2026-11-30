"""Durable Telegram delivery retries and conditional lead questions."""
from alembic import op
import sqlalchemy as sa
from database.models import LeadQuestion

revision = "20261130_delivery"
down_revision = "20261130_checkout"
branch_labels = None
depends_on = None

def upgrade():
    conn = op.get_bind()
    if "delivery_due_at" not in {col["name"] for col in sa.inspect(conn).get_columns("invoices")}:
        op.add_column("invoices", sa.Column("delivery_due_at", sa.DateTime(timezone=True)))
        op.create_index("ix_invoices_delivery_due_at", "invoices", ["delivery_due_at"])
    LeadQuestion.__table__.create(conn, checkfirst=True)

def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup.")
