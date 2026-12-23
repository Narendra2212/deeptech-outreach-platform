"""company profile and grant eligibility

Revision ID: 20261225_09
Revises: 20261224_08
"""

import sqlalchemy as sa
from alembic import op

revision = "20261225_09"
down_revision = "20261224_08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "company_facts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("value", sa.JSON(none_as_null=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "verified",
                "unverified",
                "assumption",
                "plan",
                name="factstatus",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("as_of", sa.Date(), nullable=True),
        sa.Column("verified_by", sa.String(length=320), nullable=True),
        sa.Column("recorded_by", sa.String(length=320), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("superseded_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key", "version", name="uq_company_fact_version"),
    )
    op.create_index(
        "uq_company_fact_current",
        "company_facts",
        ["key"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_table(
        "grant_sources",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("site", "feed", name="sourcekind", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("country", sa.String(length=100), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("last_read_at", sa.DateTime(), nullable=True),
        sa.Column("last_result", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("url"),
    )
    op.create_table(
        "grant_details",
        sa.Column("opportunity_id", sa.Integer(), nullable=False),
        sa.Column("funder", sa.String(length=300), nullable=True),
        sa.Column("jurisdiction", sa.String(length=200), nullable=True),
        sa.Column(
            "funding_kind",
            sa.Enum(
                "grant",
                "equity",
                "debt",
                "reimbursement",
                "subsidy",
                "prize",
                "mixed",
                "unknown",
                name="fundingkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "forthcoming",
                "closed",
                "unknown",
                name="programmestatus",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("amount_min", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("amount_max", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("matching", sa.Text(), nullable=True),
        sa.Column("eligible_expenses", sa.Text(), nullable=True),
        sa.Column("excluded_expenses", sa.Text(), nullable=True),
        sa.Column("apply_url", sa.String(length=1000), nullable=True),
        sa.Column("guidelines_url", sa.String(length=1000), nullable=True),
        sa.Column("required_documents", sa.Text(), nullable=True),
        sa.Column("contact", sa.Text(), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
        sa.Column("verified_by", sa.String(length=320), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["opportunity_id"], ["opportunities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("opportunity_id"),
    )
    op.create_table(
        "grant_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "country",
                "state",
                "max_age_years",
                "min_age_years",
                "dpiit",
                "msme",
                "incubated",
                "sector",
                "stage",
                "min_trl",
                "max_trl",
                "max_revenue",
                "min_revenue",
                "indian_ownership",
                "max_prior_support",
                "not_already_supported",
                "partner",
                "other",
                name="rulekind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("value", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("confirmed_by", sa.String(length=320), nullable=True),
        sa.Column("confirmed_on", sa.Date(), nullable=True),
        sa.Column(
            "ruling",
            sa.Enum(
                "met", "not_met", "unknown", "check", name="finding", native_enum=False, length=40
            ),
            nullable=True,
        ),
        sa.Column("ruling_evidence", sa.Text(), nullable=True),
        sa.Column("ruled_by", sa.String(length=320), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["opportunity_id"], ["opportunities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_grant_rules_opportunity_id"), "grant_rules", ["opportunity_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_grant_rules_opportunity_id"), table_name="grant_rules")
    op.drop_table("grant_rules")
    op.drop_table("grant_details")
    op.drop_table("grant_sources")
    op.drop_index(
        "uq_company_fact_current",
        table_name="company_facts",
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.drop_table("company_facts")
