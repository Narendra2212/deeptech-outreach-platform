"""investor pipeline stages, funding amounts and round terms

Revision ID: 20261226_10
Revises: 20261225_09
"""

import sqlalchemy as sa
from alembic import op

revision = "20261226_10"
down_revision = "20261225_09"
branch_labels = None
depends_on = None

STAGES = (
    "RESEARCH", "QUALIFIED", "INTRO_REQUESTED", "READY_TO_CONTACT", "CONTACTED", "MEETING",
    "DILIGENCE", "PARTNER_MEETING", "TERM_SHEET", "PASSED", "COMMITTED",
)  # fmt: skip
STATUSES = ("SOFT_CIRCLED", "VERBAL", "SIGNED", "WIRED", "WITHDRAWN")
COLUMNS = (
    ("investor_targets", "stage", "targetstage"),
    ("pipeline_events", "from_stage", "targetstage"),
    ("pipeline_events", "to_stage", "targetstage"),
    ("commitments", "status", "commitmentstatus"),
)
#: What each new value was closest to before it existed.
BEFORE = {
    "targetstage": {
        "discovered": "research", "prioritised": "qualified", "engaged": "contacted",
        "negotiation": "term_sheet", "soft_circle": "term_sheet", "documentation": "committed",
        "closed": "committed", "nurture": "contacted",
    },
    "commitmentstatus": {"hard": "verbal"},
}  # fmt: skip


def upgrade() -> None:
    # Stored as text from now on, so that a stage can be added without ALTER TYPE.
    for table, column, _ in COLUMNS:
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR(40) "
            f"USING lower({column}::text)"
        )
    op.execute("DROP TYPE targetstage")
    op.execute("DROP TYPE commitmentstatus")
    op.add_column("fundraising_rounds", sa.Column("instrument", sa.String(40), nullable=True))
    op.add_column(
        "fundraising_rounds", sa.Column("valuation_assumption", sa.Numeric(20, 2), nullable=True)
    )
    op.add_column("fundraising_rounds", sa.Column("valuation_basis", sa.Text(), nullable=True))
    op.add_column("fundraising_rounds", sa.Column("use_of_funds", sa.JSON(), nullable=True))
    op.add_column("fundraising_rounds", sa.Column("terms", sa.Text(), nullable=True))
    op.add_column("investor_targets", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_investor_targets_owner_id_users", "investor_targets", "users", ["owner_id"], ["id"],
        ondelete="SET NULL",
    )  # fmt: skip
    op.create_index("ix_investor_targets_owner_id", "investor_targets", ["owner_id"])
    op.add_column(
        "investor_targets", sa.Column("amount_requested", sa.Numeric(20, 2), nullable=True)
    )
    op.add_column("commitments", sa.Column("committed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("commitments", "committed_at")
    op.drop_column("investor_targets", "amount_requested")
    op.drop_index("ix_investor_targets_owner_id", table_name="investor_targets")
    op.drop_constraint("fk_investor_targets_owner_id_users", "investor_targets", type_="foreignkey")
    op.drop_column("investor_targets", "owner_id")
    for column in ("terms", "use_of_funds", "valuation_basis", "valuation_assumption", "instrument"):
        op.drop_column("fundraising_rounds", column)
    for name, members in (("targetstage", STAGES), ("commitmentstatus", STATUSES)):
        op.execute(f"CREATE TYPE {name} AS ENUM ({', '.join(repr(m) for m in members)})")
    for table, column, kind in COLUMNS:
        for new, old in BEFORE[kind].items():
            op.execute(f"UPDATE {table} SET {column} = '{old}' WHERE {column} = '{new}'")
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE {kind} USING upper({column})::{kind}"
        )
