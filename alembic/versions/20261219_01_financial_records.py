"""Add financial records: periods, evidence, audit trail, cap table, SAFEs.

Creates the tables holding Aerora's own financial records. Monetary columns are
NUMERIC rather than DOUBLE PRECISION because these figures reach investors and
binary floating point cannot represent decimal currency exactly.

Note on scope: this repository had no Alembic versions directory before this
revision, and the ten pre-existing tables are still created by
``Base.metadata.create_all`` at application startup rather than by a migration.
This revision therefore covers only the five new financial tables. The
``safe_instruments.investor_id`` foreign key depends on ``investors`` already
existing, so ``create_all`` must still run first on a fresh database. Bringing
the pre-existing schema under Alembic is tracked in
``docs/IMPLEMENTATION_STATUS.md`` and should be done before production
deployment.

Revision ID: 20261219_01
Revises: 20261218_00
Create Date: 2026-12-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261219_01"
down_revision = "20261218_00"
branch_labels = None
depends_on = None


# Enum types are created once and referenced with create_type=False afterwards,
# because several tables share reviewstatus and PostgreSQL rejects a duplicate
# CREATE TYPE.
financial_basis = postgresql.ENUM(
    "ACTUAL", "FORECAST", "ASSUMPTION", name="financialbasis"
)
review_status = postgresql.ENUM(
    "DRAFT", "UNDER_REVIEW", "APPROVED", "REJECTED", name="reviewstatus"
)
financial_audit_action = postgresql.ENUM(
    "CREATED",
    "UPDATED",
    "SUBMITTED_FOR_REVIEW",
    "APPROVED",
    "REJECTED",
    "DELETED",
    name="financialauditaction",
)
stakeholder_type = postgresql.ENUM(
    "COMMON", "PREFERRED", "POOL", "ADVISOR", "SAFE", name="stakeholdertype"
)

_ENUMS = (financial_basis, review_status, financial_audit_action, stakeholder_type)

MONEY = sa.Numeric(20, 2)
SHARES = sa.Numeric(24, 6)
RATIO = sa.Numeric(12, 8)


def upgrade() -> None:
    bind = op.get_bind()
    for enum in _ENUMS:
        enum.create(bind, checkfirst=True)

    op.create_table(
        "financial_periods",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column(
            "basis",
            postgresql.ENUM(name="financialbasis", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "review_status",
            postgresql.ENUM(name="reviewstatus", create_type=False),
            nullable=False,
        ),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("saas", MONEY, nullable=True),
        sa.Column("ads", MONEY, nullable=True),
        sa.Column("fde", MONEY, nullable=True),
        sa.Column("other_rev", MONEY, nullable=True),
        sa.Column("payroll", MONEY, nullable=True),
        sa.Column("infra", MONEY, nullable=True),
        sa.Column("other", MONEY, nullable=True),
        sa.Column("inflow", MONEY, nullable=True),
        sa.Column("headcount", sa.Integer(), nullable=True),
        sa.Column("traffic", sa.Integer(), nullable=True),
        sa.Column("pages", sa.Integer(), nullable=True),
        sa.Column("platforms", sa.Integer(), nullable=True),
        sa.Column("paying", sa.Integer(), nullable=True),
        sa.Column("invoices", sa.Integer(), nullable=True),
        sa.Column("users", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("approved_by", sa.String(length=200), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("month", "basis", name="uq_financial_period_month_basis"),
    )
    op.create_index(
        op.f("ix_financial_periods_id"), "financial_periods", ["id"], unique=False
    )
    op.create_index(
        op.f("ix_financial_periods_month"), "financial_periods", ["month"], unique=False
    )
    op.create_index(
        op.f("ix_financial_periods_basis"), "financial_periods", ["basis"], unique=False
    )
    op.create_index(
        op.f("ix_financial_periods_review_status"),
        "financial_periods",
        ["review_status"],
        unique=False,
    )
    op.create_index(
        "idx_financial_period_basis_status",
        "financial_periods",
        ["basis", "review_status"],
        unique=False,
    )

    op.create_table(
        "financial_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(length=100), nullable=False),
        sa.Column("source_type", sa.String(length=50), nullable=False),
        sa.Column("document_uri", sa.String(length=1000), nullable=True),
        sa.Column("document_sha256", sa.String(length=64), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("extraction_metadata", sa.JSON(), nullable=True),
        sa.Column("asserted_value", MONEY, nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_financial_evidence_id"), "financial_evidence", ["id"], unique=False
    )
    op.create_index(
        op.f("ix_financial_evidence_period_id"),
        "financial_evidence",
        ["period_id"],
        unique=False,
    )
    op.create_index(
        "idx_evidence_period_field",
        "financial_evidence",
        ["period_id", "field_name"],
        unique=False,
    )

    op.create_table(
        "financial_audit_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("entity_type", sa.String(length=100), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column(
            "action",
            postgresql.ENUM(name="financialauditaction", create_type=False),
            nullable=False,
        ),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_financial_audit_entries_id"),
        "financial_audit_entries",
        ["id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_financial_audit_entries_created_at"),
        "financial_audit_entries",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_financial_audit_entries_entity_type"),
        "financial_audit_entries",
        ["entity_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_financial_audit_entries_entity_id"),
        "financial_audit_entries",
        ["entity_id"],
        unique=False,
    )
    op.create_index(
        "idx_financial_audit_entity",
        "financial_audit_entries",
        ["entity_type", "entity_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "cap_table_stakeholders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column(
            "stakeholder_type",
            postgresql.ENUM(name="stakeholdertype", create_type=False),
            nullable=False,
        ),
        sa.Column("shares", SHARES, nullable=False),
        sa.Column("share_class", sa.String(length=100), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column(
            "review_status",
            postgresql.ENUM(name="reviewstatus", create_type=False),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_cap_table_stakeholders_id"),
        "cap_table_stakeholders",
        ["id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_cap_table_stakeholders_name"),
        "cap_table_stakeholders",
        ["name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_cap_table_stakeholders_review_status"),
        "cap_table_stakeholders",
        ["review_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_cap_table_stakeholders_is_active"),
        "cap_table_stakeholders",
        ["is_active"],
        unique=False,
    )
    op.create_index(
        "idx_stakeholder_type_active",
        "cap_table_stakeholders",
        ["stakeholder_type", "is_active"],
        unique=False,
    )

    op.create_table(
        "safe_instruments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("investor_name", sa.String(length=300), nullable=False),
        sa.Column("investor_id", sa.Integer(), nullable=True),
        sa.Column("principal", MONEY, nullable=False),
        sa.Column("valuation_cap", MONEY, nullable=True),
        sa.Column("discount", RATIO, nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("signed_on", sa.Date(), nullable=True),
        sa.Column("converted_on", sa.Date(), nullable=True),
        sa.Column("is_post_money", sa.Boolean(), nullable=False),
        sa.Column(
            "review_status",
            postgresql.ENUM(name="reviewstatus", create_type=False),
            nullable=False,
        ),
        sa.Column("document_uri", sa.String(length=1000), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["investor_id"], ["investors.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_safe_instruments_id"), "safe_instruments", ["id"], unique=False
    )
    op.create_index(
        op.f("ix_safe_instruments_investor_name"),
        "safe_instruments",
        ["investor_name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_safe_instruments_investor_id"),
        "safe_instruments",
        ["investor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_safe_instruments_review_status"),
        "safe_instruments",
        ["review_status"],
        unique=False,
    )
    op.create_index(
        "idx_safe_converted", "safe_instruments", ["converted_on"], unique=False
    )


def downgrade() -> None:
    op.drop_table("safe_instruments")
    op.drop_table("cap_table_stakeholders")
    op.drop_table("financial_audit_entries")
    op.drop_table("financial_evidence")
    op.drop_table("financial_periods")

    bind = op.get_bind()
    for enum in _ENUMS:
        enum.drop(bind, checkfirst=True)
