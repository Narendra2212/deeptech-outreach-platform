"""Add composite cooldown lookup index on send_ledger

Revision ID: 20270110_25
Revises: 20270109_24
"""

from alembic import op

revision = "20270110_25"
down_revision = "20270109_24"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "idx_send_ledger_cooldown_lookup",
        "send_ledger",
        ["recipient_normalized", "dispatch_status", "reserved_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_send_ledger_cooldown_lookup", table_name="send_ledger")
