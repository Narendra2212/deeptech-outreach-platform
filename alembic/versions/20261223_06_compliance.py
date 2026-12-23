"""Compliance register: obligations, dated entries and evidence.

Revision ID: 20261223_06
Revises: 20261222_05
"""

import sqlalchemy as sa
from alembic import op

revision = "20261223_06"
down_revision = "20261222_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "compliance_obligations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requirement", sa.String(length=300), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column(
            "category",
            sa.Enum(
                "corporate",
                "tax",
                "employment",
                "contract",
                "intellectual_property",
                "licence",
                "insurance",
                "recognition",
                "drone",
                "other",
                name="category",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("jurisdiction", sa.String(length=200), nullable=False),
        sa.Column("authority", sa.String(length=300), nullable=True),
        sa.Column("rule", sa.Text(), nullable=True),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
        sa.Column(
            "applicability",
            sa.Enum(
                "undetermined",
                "applies",
                "does_not_apply",
                name="applicability",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("applicability_reason", sa.Text(), nullable=True),
        sa.Column("assessed_by", sa.String(length=320), nullable=True),
        sa.Column("applicability_review", sa.Text(), nullable=True),
        sa.Column("applicability_reviewed_by", sa.String(length=500), nullable=True),
        sa.Column("applicability_reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("reviewer_id", sa.Integer(), nullable=True),
        sa.Column(
            "profession",
            sa.Enum(
                "chartered_accountant",
                "company_secretary",
                "lawyer",
                "regulatory_consultant",
                name="profession",
                native_enum=False,
                length=40,
            ),
            nullable=True,
        ),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("next_action", sa.Text(), nullable=True),
        sa.Column("recurs_every_months", sa.Integer(), nullable=True),
        sa.Column("repeats_from", sa.Date(), nullable=True),
        sa.Column("notice_days", sa.Integer(), nullable=False),
        sa.Column("renews_on", sa.Date(), nullable=True),
        sa.Column("starter_key", sa.String(length=80), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("notice_days BETWEEN 0 AND 365", name="ck_obligation_notice"),
        sa.CheckConstraint("recurs_every_months BETWEEN 1 AND 120", name="ck_obligation_recurs"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("starter_key"),
    )
    op.create_index(
        op.f("ix_compliance_obligations_applicability"),
        "compliance_obligations",
        ["applicability"],
        unique=False,
    )
    op.create_index(
        op.f("ix_compliance_obligations_category"),
        "compliance_obligations",
        ["category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_compliance_obligations_owner_id"),
        "compliance_obligations",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_compliance_obligations_renews_on"),
        "compliance_obligations",
        ["renews_on"],
        unique=False,
    )
    op.create_index(
        op.f("ix_compliance_obligations_reviewer_id"),
        "compliance_obligations",
        ["reviewer_id"],
        unique=False,
    )
    op.create_table(
        "compliance_filings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("obligation_id", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=100), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("due_confirmed", sa.Boolean(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "open",
                "prepared",
                "reviewed",
                "completed",
                name="filingstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("prepared_by", sa.String(length=320), nullable=True),
        sa.Column("prepared_at", sa.DateTime(), nullable=True),
        sa.Column("preparation_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=500), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("reference", sa.String(length=300), nullable=True),
        sa.Column("completed_by", sa.String(length=320), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["obligation_id"],
            ["compliance_obligations.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("obligation_id", "due_on", name="uq_filing_due"),
    )
    op.create_index(
        op.f("ix_compliance_filings_due_on"), "compliance_filings", ["due_on"], unique=False
    )
    op.create_index(
        op.f("ix_compliance_filings_obligation_id"),
        "compliance_filings",
        ["obligation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_compliance_filings_state"), "compliance_filings", ["state"], unique=False
    )
    op.create_table(
        "compliance_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("obligation_id", sa.Integer(), nullable=False),
        sa.Column("filing_id", sa.Integer(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "supporting", "acknowledgement", name="evidencekind", native_enum=False, length=40
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("location", sa.String(length=1000), nullable=True),
        sa.Column("filename", sa.String(length=200), nullable=True),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=True),
        sa.Column("added_by", sa.String(length=320), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.Column("withdrawn_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("(location IS NULL) <> (content IS NULL)", name="ck_evidence_one_place"),
        sa.ForeignKeyConstraint(
            ["filing_id"],
            ["compliance_filings.id"],
        ),
        sa.ForeignKeyConstraint(
            ["obligation_id"],
            ["compliance_obligations.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_compliance_evidence_filing_id"), "compliance_evidence", ["filing_id"], unique=False
    )
    op.create_index(
        op.f("ix_compliance_evidence_obligation_id"),
        "compliance_evidence",
        ["obligation_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_compliance_evidence_obligation_id"), table_name="compliance_evidence")
    op.drop_index(op.f("ix_compliance_evidence_filing_id"), table_name="compliance_evidence")
    op.drop_table("compliance_evidence")
    op.drop_index(op.f("ix_compliance_filings_state"), table_name="compliance_filings")
    op.drop_index(op.f("ix_compliance_filings_obligation_id"), table_name="compliance_filings")
    op.drop_index(op.f("ix_compliance_filings_due_on"), table_name="compliance_filings")
    op.drop_table("compliance_filings")
    op.drop_index(
        op.f("ix_compliance_obligations_reviewer_id"), table_name="compliance_obligations"
    )
    op.drop_index(op.f("ix_compliance_obligations_renews_on"), table_name="compliance_obligations")
    op.drop_index(op.f("ix_compliance_obligations_owner_id"), table_name="compliance_obligations")
    op.drop_index(op.f("ix_compliance_obligations_category"), table_name="compliance_obligations")
    op.drop_index(
        op.f("ix_compliance_obligations_applicability"), table_name="compliance_obligations"
    )
    op.drop_table("compliance_obligations")
