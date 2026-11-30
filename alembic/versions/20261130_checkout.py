"""Upgrade previously deployed invoice schema without discarding transaction data."""
from alembic import op
import sqlalchemy as sa
from database.models import BroadcastJob
from bot.localization import LanguagePreference

revision = "20261130_checkout"
down_revision = "85af0b852bfe"
branch_labels = None
depends_on = None

def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if "deposit_address" not in {c["name"] for c in inspector.get_columns("invoices")}:
        op.add_column("invoices", sa.Column("deposit_address", sa.String(64)))
    unique = inspector.get_unique_constraints("invoices") + inspector.get_indexes("invoices")
    if not any(c["column_names"] == ["tx_hash"] and c.get("unique", True) for c in unique):
        op.create_index("uq_invoice_transaction", "invoices", ["tx_hash"], unique=True)
    BroadcastJob.__table__.create(conn, checkfirst=True)
    LanguagePreference.__table__.create(conn, checkfirst=True)

def downgrade():
    raise RuntimeError("Restore a backup to preserve payment records.")
