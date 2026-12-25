"""AI for investors and grants: its work, repeating searches, and what it read and wrote

Revision ID: 20270108_23
Revises: 20270107_22
"""

import sqlalchemy as sa
from alembic import op

revision = "20270108_23"
down_revision = "20270107_22"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "funding_plans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("investors", "grants", name="plankind", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=60), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column("brief", sa.JSON(), nullable=False),
        sa.Column("every_days", sa.Integer(), nullable=False),
        sa.Column("is_on", sa.Boolean(), nullable=False),
        sa.Column("switched_on_by", sa.String(length=320), nullable=False),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("subject"),
    )
    op.create_table(
        "funding_work",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "find_investors",
                "read_investors",
                "write_pitch",
                "find_grants",
                "read_grants",
                "write_application",
                name="workkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=60), nullable=False),
        sa.Column("brief", sa.JSON(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "queued",
                "running",
                "stopping",
                "done",
                "failed",
                name="workstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("done", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("notes", sa.JSON(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("started_by", sa.String(length=320), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("plan_id", sa.Integer(), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["plan_id"], ["funding_plans.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_funding_work_plan_id"), "funding_work", ["plan_id"], unique=False)
    op.create_index(op.f("ix_funding_work_subject"), "funding_work", ["subject"], unique=False)
    op.create_index(
        "uq_funding_work_active",
        "funding_work",
        ["subject"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running', 'stopping')"),
    )
    op.add_column(
        "fundraising_rounds", sa.Column("pitch", sa.JSON(none_as_null=True), nullable=True)
    )
    op.add_column(
        "grant_applications", sa.Column("sections", sa.JSON(none_as_null=True), nullable=True)
    )
    op.add_column(
        "grant_applications", sa.Column("review", sa.JSON(none_as_null=True), nullable=True)
    )
    op.add_column("grant_details", sa.Column("asks", sa.JSON(none_as_null=True), nullable=True))
    op.add_column("grant_details", sa.Column("fit", sa.JSON(none_as_null=True), nullable=True))
    op.add_column("grant_details", sa.Column("doubts", sa.JSON(none_as_null=True), nullable=True))
    op.add_column(
        "investor_firms", sa.Column("published", sa.JSON(none_as_null=True), nullable=True)
    )
    op.add_column(
        "investor_targets", sa.Column("analysis", sa.JSON(none_as_null=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("investor_targets", "analysis")
    op.drop_column("investor_firms", "published")
    op.drop_column("grant_details", "doubts")
    op.drop_column("grant_details", "fit")
    op.drop_column("grant_details", "asks")
    op.drop_column("grant_applications", "review")
    op.drop_column("grant_applications", "sections")
    op.drop_column("fundraising_rounds", "pitch")
    op.drop_index(
        "uq_funding_work_active",
        table_name="funding_work",
        postgresql_where=sa.text("state IN ('queued', 'running', 'stopping')"),
    )
    op.drop_index(op.f("ix_funding_work_subject"), table_name="funding_work")
    op.drop_index(op.f("ix_funding_work_plan_id"), table_name="funding_work")
    op.drop_table("funding_work")
    op.drop_table("funding_plans")
