"""Add app_secrets: encrypted credentials configurable from the UI.

Only ciphertext and a masked hint are stored. The plaintext is recoverable
solely with SECRET_ENCRYPTION_KEY from the environment, so a database dump
alone does not disclose credentials.

Revision ID: 20261220_04
Revises: 20261219_03
Create Date: 2026-12-20
"""

from alembic import op
import sqlalchemy as sa

revision = "20261220_04"
down_revision = "20261219_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_secrets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("hint", sa.String(length=50), nullable=True),
        sa.Column("updated_by", sa.String(length=200), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_app_secret_name"),
    )
    op.create_index(op.f("ix_app_secrets_id"), "app_secrets", ["id"], unique=False)
    op.create_index(op.f("ix_app_secrets_name"), "app_secrets", ["name"], unique=True)


def downgrade() -> None:
    op.drop_table("app_secrets")
