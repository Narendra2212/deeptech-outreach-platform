"""Add agent_runs: the structured record of each skill an agent executes.

Replaces the upstream skills' file-based outputs with a platform record. Exists
for accountability as much as retrieval: when an agent states a financial
figure, this row shows which skill ran, which figures it was given, and whether
those figures had cleared review.

Reuses the ``financialbasis`` and ``reviewstatus`` enum types created in
``20261219_01``, so they are referenced with ``create_type=False``.

Revision ID: 20261219_02
Revises: 20261219_01
Create Date: 2026-12-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261219_02"
down_revision = "20261219_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("agent_name", sa.String(length=100), nullable=False),
        sa.Column("skill_name", sa.String(length=200), nullable=False),
        sa.Column("skill_pack", sa.String(length=100), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("output", sa.Text(), nullable=False),
        sa.Column("figures_used", sa.JSON(), nullable=True),
        sa.Column("figures_month", sa.String(length=7), nullable=True),
        sa.Column(
            "figures_basis",
            postgresql.ENUM(name="financialbasis", create_type=False),
            nullable=True,
        ),
        sa.Column("figures_approved", sa.Boolean(), nullable=False),
        sa.Column(
            "review_status",
            postgresql.ENUM(name="reviewstatus", create_type=False),
            nullable=False,
        ),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agent_runs_id"), "agent_runs", ["id"], unique=False)
    op.create_index(
        op.f("ix_agent_runs_created_at"), "agent_runs", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_agent_runs_agent_name"), "agent_runs", ["agent_name"], unique=False
    )
    op.create_index(
        op.f("ix_agent_runs_skill_name"), "agent_runs", ["skill_name"], unique=False
    )
    op.create_index(
        op.f("ix_agent_runs_review_status"),
        "agent_runs",
        ["review_status"],
        unique=False,
    )
    op.create_index(
        "idx_agent_run_agent_skill",
        "agent_runs",
        ["agent_name", "skill_name", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_agent_run_review", "agent_runs", ["review_status", "created_at"], unique=False
    )


def downgrade() -> None:
    op.drop_table("agent_runs")
