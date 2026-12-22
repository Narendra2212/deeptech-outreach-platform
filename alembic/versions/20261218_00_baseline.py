"""Baseline: the ten tables that predate Alembic.

They were only ever created by ``create_all`` at startup, so a fresh database
could not be built from migrations alone. A database that already has them is
stamped past this revision rather than running it; see src/database/migrate.py.

Revision ID: 20261218_00
Revises: (none)
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261218_00"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "duplicate_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=100), nullable=False),
        sa.Column("canonical_id", sa.Integer(), nullable=False),
        sa.Column("duplicate_id", sa.Integer(), nullable=False),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("merge_fields", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_duplicate_records_id"), "duplicate_records", ["id"], unique=False)
    op.create_table(
        "investors",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("slug", sa.String(length=500), nullable=False),
        sa.Column("investor_type", sa.String(length=100), nullable=False),
        sa.Column("sectors", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("investment_thesis", sa.Text(), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=False),
        sa.Column("city", sa.String(length=200), nullable=True),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("ticket_size_min", sa.Float(), nullable=True),
        sa.Column("ticket_size_max", sa.Float(), nullable=True),
        sa.Column("ticket_currency", sa.String(length=10), nullable=False),
        sa.Column("investment_stages", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("aum", sa.String(length=200), nullable=True),
        sa.Column("email", sa.String(length=300), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("twitter_url", sa.String(length=500), nullable=True),
        sa.Column("portfolio", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("raw_data", sa.JSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("relevance_score", sa.Float(), nullable=True),
        sa.Column(
            "priority",
            sa.Enum("CRITICAL", "HIGH", "MEDIUM", "LOW", name="priority"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_investor_sectors", "investors", ["sectors"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "idx_investor_type_country", "investors", ["investor_type", "country"], unique=False
    )
    op.create_index(op.f("ix_investors_country"), "investors", ["country"], unique=False)
    op.create_index(op.f("ix_investors_id"), "investors", ["id"], unique=False)
    op.create_index(
        op.f("ix_investors_investor_type"), "investors", ["investor_type"], unique=False
    )
    op.create_index(op.f("ix_investors_name"), "investors", ["name"], unique=False)
    op.create_index(op.f("ix_investors_slug"), "investors", ["slug"], unique=True)
    op.create_table(
        "opportunities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("slug", sa.String(length=500), nullable=False),
        sa.Column(
            "opportunity_type",
            sa.Enum(
                "ACCELERATOR",
                "INCUBATOR",
                "GRANT",
                "VC",
                "ANGEL_NETWORK",
                "COMPETITION",
                "GOVERNMENT_PROGRAM",
                "STARTUP_PROGRAM",
                "CHALLENGE",
                "INNOVATION_HUB",
                "TECHNOLOGY_TRANSFER",
                "COMMERCIALIZATION",
                name="opportunitytype",
            ),
            nullable=False,
        ),
        sa.Column("sectors", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("country", sa.String(length=100), nullable=False),
        sa.Column("city", sa.String(length=200), nullable=True),
        sa.Column("location", sa.String(length=500), nullable=True),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("application_url", sa.String(length=500), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("eligibility", sa.Text(), nullable=True),
        sa.Column("requirements", sa.Text(), nullable=True),
        sa.Column("funding_amount", sa.String(length=200), nullable=True),
        sa.Column("funding_min", sa.Float(), nullable=True),
        sa.Column("funding_max", sa.Float(), nullable=True),
        sa.Column("funding_currency", sa.String(length=10), nullable=False),
        sa.Column("equity_percentage", sa.Float(), nullable=True),
        sa.Column(
            "investment_stage",
            sa.Enum(
                "PRE_SEED",
                "SEED",
                "SERIES_A",
                "SERIES_B",
                "SERIES_C",
                "GROWTH",
                "LATE_STAGE",
                name="investmentstage",
            ),
            nullable=True,
        ),
        sa.Column(
            "trl_level",
            sa.Enum(
                "TRL_1",
                "TRL_2",
                "TRL_3",
                "TRL_4",
                "TRL_5",
                "TRL_6",
                "TRL_7",
                "TRL_8",
                "TRL_9",
                name="trllevel",
            ),
            nullable=True,
        ),
        sa.Column("program_duration", sa.String(length=200), nullable=True),
        sa.Column("application_opens", sa.Date(), nullable=True),
        sa.Column("application_closes", sa.Date(), nullable=True),
        sa.Column("is_rolling", sa.Boolean(), nullable=False),
        sa.Column("email", sa.String(length=300), nullable=True),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("twitter_url", sa.String(length=500), nullable=True),
        sa.Column("contact_form_url", sa.String(length=500), nullable=True),
        sa.Column("public_email", sa.String(length=300), nullable=True),
        sa.Column("portfolio", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("raw_data", sa.JSON(), nullable=True),
        sa.Column("opportunity_score", sa.Float(), nullable=True),
        sa.Column(
            "priority",
            sa.Enum("CRITICAL", "HIGH", "MEDIUM", "LOW", name="priority"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("last_scraped_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_opportunity_score", "opportunities", ["opportunity_score"], unique=False)
    op.create_index(
        "idx_opportunity_sectors",
        "opportunities",
        ["sectors"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "idx_opportunity_type_country",
        "opportunities",
        ["opportunity_type", "country"],
        unique=False,
    )
    op.create_index(op.f("ix_opportunities_country"), "opportunities", ["country"], unique=False)
    op.create_index(op.f("ix_opportunities_id"), "opportunities", ["id"], unique=False)
    op.create_index(op.f("ix_opportunities_name"), "opportunities", ["name"], unique=False)
    op.create_index(
        op.f("ix_opportunities_opportunity_type"),
        "opportunities",
        ["opportunity_type"],
        unique=False,
    )
    op.create_index(op.f("ix_opportunities_slug"), "opportunities", ["slug"], unique=True)
    op.create_table(
        "outreach_templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("template_type", sa.String(length=100), nullable=False),
        sa.Column("subject_template", sa.String(length=500), nullable=False),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.Column("sectors", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("opportunity_types", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("usage_count", sa.Integer(), nullable=False),
        sa.Column("variables", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_outreach_templates_id"), "outreach_templates", ["id"], unique=False)
    op.create_index(
        op.f("ix_outreach_templates_template_type"),
        "outreach_templates",
        ["template_type"],
        unique=False,
    )
    op.create_table(
        "scraping_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(length=100), nullable=False),
        sa.Column("source", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("items_found", sa.Integer(), nullable=False),
        sa.Column("items_processed", sa.Integer(), nullable=False),
        sa.Column("items_failed", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("schedule", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_scraping_job_status_type", "scraping_jobs", ["status", "job_type"], unique=False
    )
    op.create_index(op.f("ix_scraping_jobs_id"), "scraping_jobs", ["id"], unique=False)
    op.create_index(op.f("ix_scraping_jobs_job_type"), "scraping_jobs", ["job_type"], unique=False)
    op.create_index(op.f("ix_scraping_jobs_status"), "scraping_jobs", ["status"], unique=False)
    op.create_table(
        "startups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("slug", sa.String(length=500), nullable=False),
        sa.Column("sectors", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("technology", sa.Text(), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=False),
        sa.Column("city", sa.String(length=200), nullable=True),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("funding_total", sa.Float(), nullable=True),
        sa.Column("funding_currency", sa.String(length=10), nullable=False),
        sa.Column(
            "funding_stage",
            sa.Enum(
                "PRE_SEED",
                "SEED",
                "SERIES_A",
                "SERIES_B",
                "SERIES_C",
                "GROWTH",
                "LATE_STAGE",
                name="investmentstage",
            ),
            nullable=True,
        ),
        sa.Column("founded_year", sa.Integer(), nullable=True),
        sa.Column("employees", sa.String(length=50), nullable=True),
        sa.Column("founders", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("investors", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("raw_data", sa.JSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_startups_country"), "startups", ["country"], unique=False)
    op.create_index(op.f("ix_startups_id"), "startups", ["id"], unique=False)
    op.create_index(op.f("ix_startups_name"), "startups", ["name"], unique=False)
    op.create_index(op.f("ix_startups_slug"), "startups", ["slug"], unique=True)
    op.create_table(
        "applications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "DISCOVERED",
                "SAVED",
                "APPLIED",
                "IN_REVIEW",
                "ACCEPTED",
                "REJECTED",
                "FOLLOW_UP",
                "WITHDRAWN",
                name="applicationstatus",
            ),
            nullable=False,
        ),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.Column("submitted_by", sa.String(length=300), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("documents", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("reminder_date", sa.Date(), nullable=True),
        sa.Column("follow_up_date", sa.Date(), nullable=True),
        sa.Column(
            "priority",
            sa.Enum("CRITICAL", "HIGH", "MEDIUM", "LOW", name="priority"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["opportunities.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_application_reminder", "applications", ["reminder_date"], unique=False)
    op.create_index("idx_application_status", "applications", ["status"], unique=False)
    op.create_index(op.f("ix_applications_id"), "applications", ["id"], unique=False)
    op.create_table(
        "contacts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), nullable=True),
        sa.Column("startup_id", sa.Integer(), nullable=True),
        sa.Column("investor_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("role", sa.String(length=200), nullable=True),
        sa.Column("email", sa.String(length=300), nullable=True),
        sa.Column(
            "email_status",
            sa.Enum(
                "VALID",
                "INVALID",
                "DISPOSABLE",
                "CATCH_ALL",
                "UNKNOWN",
                "UNVERIFIED",
                name="emailstatus",
            ),
            nullable=False,
        ),
        sa.Column("email_verified_at", sa.DateTime(), nullable=True),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("twitter_url", sa.String(length=500), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["investor_id"],
            ["investors.id"],
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["opportunities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["startup_id"],
            ["startups.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("opportunity_id", "email", name="uq_contact_opportunity_email"),
    )
    op.create_index(op.f("ix_contacts_id"), "contacts", ["id"], unique=False)
    op.create_table(
        "sent_outreach",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("template_id", sa.Integer(), nullable=True),
        sa.Column("recipient_type", sa.String(length=100), nullable=False),
        sa.Column("recipient_id", sa.Integer(), nullable=False),
        sa.Column("recipient_email", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("opened_at", sa.DateTime(), nullable=True),
        sa.Column("replied_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["outreach_templates.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_sent_outreach_status", "sent_outreach", ["status"], unique=False)
    op.create_index(op.f("ix_sent_outreach_id"), "sent_outreach", ["id"], unique=False)
    op.create_table(
        "application_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column(
            "from_status",
            sa.Enum(
                "DISCOVERED",
                "SAVED",
                "APPLIED",
                "IN_REVIEW",
                "ACCEPTED",
                "REJECTED",
                "FOLLOW_UP",
                "WITHDRAWN",
                name="applicationstatus",
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "DISCOVERED",
                "SAVED",
                "APPLIED",
                "IN_REVIEW",
                "ACCEPTED",
                "REJECTED",
                "FOLLOW_UP",
                "WITHDRAWN",
                name="applicationstatus",
            ),
            nullable=False,
        ),
        sa.Column("changed_by", sa.String(length=300), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["applications.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_application_history_id"), "application_history", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_application_history_id"), table_name="application_history")
    op.drop_table("application_history")
    op.drop_index(op.f("ix_sent_outreach_id"), table_name="sent_outreach")
    op.drop_index("idx_sent_outreach_status", table_name="sent_outreach")
    op.drop_table("sent_outreach")
    op.drop_index(op.f("ix_contacts_id"), table_name="contacts")
    op.drop_table("contacts")
    op.drop_index(op.f("ix_applications_id"), table_name="applications")
    op.drop_index("idx_application_status", table_name="applications")
    op.drop_index("idx_application_reminder", table_name="applications")
    op.drop_table("applications")
    op.drop_index(op.f("ix_startups_slug"), table_name="startups")
    op.drop_index(op.f("ix_startups_name"), table_name="startups")
    op.drop_index(op.f("ix_startups_id"), table_name="startups")
    op.drop_index(op.f("ix_startups_country"), table_name="startups")
    op.drop_table("startups")
    op.drop_index(op.f("ix_scraping_jobs_status"), table_name="scraping_jobs")
    op.drop_index(op.f("ix_scraping_jobs_job_type"), table_name="scraping_jobs")
    op.drop_index(op.f("ix_scraping_jobs_id"), table_name="scraping_jobs")
    op.drop_index("idx_scraping_job_status_type", table_name="scraping_jobs")
    op.drop_table("scraping_jobs")
    op.drop_index(op.f("ix_outreach_templates_template_type"), table_name="outreach_templates")
    op.drop_index(op.f("ix_outreach_templates_id"), table_name="outreach_templates")
    op.drop_table("outreach_templates")
    op.drop_index(op.f("ix_opportunities_slug"), table_name="opportunities")
    op.drop_index(op.f("ix_opportunities_opportunity_type"), table_name="opportunities")
    op.drop_index(op.f("ix_opportunities_name"), table_name="opportunities")
    op.drop_index(op.f("ix_opportunities_id"), table_name="opportunities")
    op.drop_index(op.f("ix_opportunities_country"), table_name="opportunities")
    op.drop_index("idx_opportunity_type_country", table_name="opportunities")
    op.drop_index("idx_opportunity_sectors", table_name="opportunities", postgresql_using="gin")
    op.drop_index("idx_opportunity_score", table_name="opportunities")
    op.drop_table("opportunities")
    op.drop_index(op.f("ix_investors_slug"), table_name="investors")
    op.drop_index(op.f("ix_investors_name"), table_name="investors")
    op.drop_index(op.f("ix_investors_investor_type"), table_name="investors")
    op.drop_index(op.f("ix_investors_id"), table_name="investors")
    op.drop_index(op.f("ix_investors_country"), table_name="investors")
    op.drop_index("idx_investor_type_country", table_name="investors")
    op.drop_index("idx_investor_sectors", table_name="investors", postgresql_using="gin")
    op.drop_table("investors")
    op.drop_index(op.f("ix_duplicate_records_id"), table_name="duplicate_records")
    op.drop_table("duplicate_records")
    # Dropping a table does not drop the enum types it used.
    for name in (
        "applicationstatus",
        "emailstatus",
        "investmentstage",
        "opportunitytype",
        "priority",
        "trllevel",
    ):
        op.execute(f"DROP TYPE IF EXISTS {name}")
