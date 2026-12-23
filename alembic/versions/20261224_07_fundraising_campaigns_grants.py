"""fundraising campaigns grants lead generation

Revision ID: 20261224_07
Revises: 20261223_06
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_07"
down_revision = "20261223_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_room_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column(
            "access",
            sa.Enum("internal", "investors", name="fileaccess", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("cleared_by", sa.String(length=320), nullable=True),
        sa.Column("filename", sa.String(length=200), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("uploaded_by", sa.String(length=320), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "audience",
            sa.Enum("customers", "investors", name="audience", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "draft",
                "pending_approval",
                "active",
                "paused",
                "finished",
                "cancelled",
                name="campaignstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("sender_name", sa.String(length=200), nullable=False),
        sa.Column("daily_limit", sa.Integer(), nullable=False),
        sa.Column("paused_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=320), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("daily_limit BETWEEN 1 AND 50", name="ck_campaign_limit"),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_campaigns_audience"), "campaigns", ["audience"], unique=False)
    op.create_index(op.f("ix_campaigns_state"), "campaigns", ["state"], unique=False)
    op.create_table(
        "grant_applications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), nullable=True),
        sa.Column("programme", sa.String(length=500), nullable=False),
        sa.Column("funder", sa.String(length=300), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
        sa.Column("closes_on", sa.Date(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "preparing",
                "pending_approval",
                "submitted",
                "clarification",
                "awarded",
                "rejected",
                "withdrawn",
                "closed",
                name="grantstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount_requested", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("amount_awarded", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("draft", sa.Text(), nullable=True),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("reference", sa.String(length=300), nullable=True),
        sa.Column("acknowledgement", sa.Text(), nullable=True),
        sa.Column("agreement", sa.Text(), nullable=True),
        sa.Column("project", sa.String(length=140), nullable=True),
        sa.Column("outcome_note", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["opportunity_id"], ["opportunities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_grant_applications_closes_on"), "grant_applications", ["closes_on"], unique=False
    )
    op.create_index(
        op.f("ix_grant_applications_opportunity_id"),
        "grant_applications",
        ["opportunity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_grant_applications_state"), "grant_applications", ["state"], unique=False
    )
    op.create_table(
        "campaign_steps",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("campaign_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("wait_days", sa.Integer(), nullable=False),
        sa.Column("subject", sa.String(length=400), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_campaign_steps_campaign_id"), "campaign_steps", ["campaign_id"], unique=False
    )
    op.create_table(
        "grant_budget_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=200), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_grant_budget_amount"),
        sa.ForeignKeyConstraint(["application_id"], ["grant_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("application_id", "category", name="uq_grant_budget_category"),
    )
    op.create_index(
        op.f("ix_grant_budget_lines_application_id"),
        "grant_budget_lines",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "grant_milestones",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("completion_evidence", sa.Text(), nullable=True),
        sa.Column("completed_on", sa.Date(), nullable=True),
        sa.Column("received_amount", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=True),
        sa.Column("bank_reference", sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["grant_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_grant_milestones_application_id"),
        "grant_milestones",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "grant_requirements",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("met_by", sa.String(length=320), nullable=True),
        sa.Column("met_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["grant_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_grant_requirements_application_id"),
        "grant_requirements",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "grant_expenses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("budget_line_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("spent_on", sa.Date(), nullable=False),
        sa.Column("document", sa.String(length=300), nullable=False),
        sa.Column("recorded_by", sa.String(length=320), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_grant_expense_amount"),
        sa.ForeignKeyConstraint(["application_id"], ["grant_applications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["budget_line_id"],
            ["grant_budget_lines.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document"),
    )
    op.create_index(
        op.f("ix_grant_expenses_application_id"), "grant_expenses", ["application_id"], unique=False
    )
    op.create_table(
        "sales_account_findings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "email",
                "phone",
                "tender_page",
                "vendor_page",
                name="findingkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("value", sa.String(length=1000), nullable=False),
        sa.Column("context", sa.Text(), nullable=True),
        sa.Column("page_url", sa.String(length=1000), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=True),
        sa.Column("is_dismissed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["sales_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["sales_contacts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "kind", "value", name="uq_finding_once"),
    )
    op.create_index(
        op.f("ix_sales_account_findings_account_id"),
        "sales_account_findings",
        ["account_id"],
        unique=False,
    )
    op.create_table(
        "campaign_recipients",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("campaign_id", sa.Integer(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=True),
        sa.Column("lead_id", sa.Integer(), nullable=True),
        sa.Column("person_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "ready",
                "active",
                "replied",
                "finished",
                "stopped",
                name="recipientstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("stopped_reason", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("note_by", sa.String(length=320), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("(contact_id IS NULL) <> (person_id IS NULL)", name="ck_recipient_one"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["sales_contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lead_id"], ["sales_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["investor_people.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "contact_id", name="uq_campaign_contact"),
        sa.UniqueConstraint("campaign_id", "person_id", name="uq_campaign_person"),
    )
    op.create_index(
        op.f("ix_campaign_recipients_campaign_id"),
        "campaign_recipients",
        ["campaign_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_campaign_recipients_contact_id"),
        "campaign_recipients",
        ["contact_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_campaign_recipients_person_id"), "campaign_recipients", ["person_id"], unique=False
    )
    op.create_index(
        op.f("ix_campaign_recipients_state"), "campaign_recipients", ["state"], unique=False
    )
    op.create_table(
        "data_room_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("recipient", sa.String(length=300), nullable=False),
        sa.Column("valid_days", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.String(length=320), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=True),
        sa.Column("issued_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index(
        op.f("ix_data_room_links_target_id"), "data_room_links", ["target_id"], unique=False
    )
    op.create_table(
        "investor_activities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "note",
                "email_sent",
                "email_reply",
                "call",
                "meeting",
                "site_survey",
                "linkedin",
                "document",
                "stage_change",
                name="activitykind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("firm_id", sa.Integer(), nullable=True),
        sa.Column("person_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(length=320), nullable=False),
        sa.Column(
            "reply_class",
            sa.Enum(
                "positive",
                "question",
                "not_now",
                "negative",
                "unsubscribe",
                "out_of_office",
                "bounce",
                "wrong_person",
                "unclear",
                name="replyclass",
                native_enum=False,
                length=40,
            ),
            nullable=True,
        ),
        sa.Column("external_id", sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(["firm_id"], ["investor_firms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["investor_people.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_id"),
    )
    op.create_index(
        op.f("ix_investor_activities_firm_id"), "investor_activities", ["firm_id"], unique=False
    )
    op.create_index(
        op.f("ix_investor_activities_person_id"), "investor_activities", ["person_id"], unique=False
    )
    op.create_index(
        op.f("ix_investor_activities_target_id"), "investor_activities", ["target_id"], unique=False
    )
    op.create_table(
        "data_room_link_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("link_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["data_room_files.id"],
        ),
        sa.ForeignKeyConstraint(["link_id"], ["data_room_links.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("link_id", "file_id", name="uq_link_file"),
    )
    op.create_index(
        op.f("ix_data_room_link_files_link_id"), "data_room_link_files", ["link_id"], unique=False
    )
    op.create_table(
        "data_room_views",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("link_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=True),
        sa.Column("viewed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["data_room_files.id"],
        ),
        sa.ForeignKeyConstraint(["link_id"], ["data_room_links.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_data_room_views_link_id"), "data_room_views", ["link_id"], unique=False
    )
    op.add_column("commitments", sa.Column("agreement", sa.Text(), nullable=True))
    op.add_column("commitments", sa.Column("bank_reference", sa.String(length=300), nullable=True))
    op.add_column("fundraising_rounds", sa.Column("sectors", sa.JSON(), nullable=True))
    op.add_column("fundraising_rounds", sa.Column("country", sa.String(length=100), nullable=True))
    op.add_column("investor_firms", sa.Column("source_url", sa.String(length=1000), nullable=True))
    op.add_column("investor_firms", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column("investor_firms", sa.Column("last_verified_on", sa.Date(), nullable=True))
    op.add_column(
        "investor_firms",
        sa.Column(
            "confidence",
            sa.Enum(
                "unverified",
                "low",
                "medium",
                "high",
                name="confidence",
                native_enum=False,
                length=40,
            ),
            server_default="unverified",
            nullable=False,
        ),
    )
    op.add_column("investor_people", sa.Column("source_url", sa.String(length=1000), nullable=True))
    op.add_column("investor_people", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column("investor_people", sa.Column("last_verified_on", sa.Date(), nullable=True))
    op.add_column(
        "investor_people",
        sa.Column(
            "lawful_basis",
            sa.Enum(
                "none",
                "consent",
                "existing_relationship",
                "published_business_contact",
                name="lawfulbasis",
                native_enum=False,
                length=40,
            ),
            server_default="none",
            nullable=False,
        ),
    )
    op.add_column("investor_people", sa.Column("lawful_basis_note", sa.Text(), nullable=True))
    op.add_column("investor_people", sa.Column("email_invalid_at", sa.DateTime(), nullable=True))
    op.add_column(
        "outreach_messages", sa.Column("campaign_recipient_id", sa.Integer(), nullable=True)
    )
    op.add_column("outreach_messages", sa.Column("campaign_position", sa.Integer(), nullable=True))
    op.create_index(
        op.f("ix_outreach_messages_campaign_recipient_id"),
        "outreach_messages",
        ["campaign_recipient_id"],
        unique=False,
    )
    op.create_foreign_key(
        "outreach_messages_campaign_recipient_id_fkey",
        "outreach_messages",
        "campaign_recipients",
        ["campaign_recipient_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("sales_accounts", sa.Column("researched_at", sa.DateTime(), nullable=True))
    op.add_column("sales_accounts", sa.Column("research_note", sa.Text(), nullable=True))
    op.add_column(
        "sales_segments", sa.Column("next_query", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("sales_segments", sa.Column("last_searched_at", sa.DateTime(), nullable=True))
    op.add_column("sales_segments", sa.Column("last_result", sa.JSON(), nullable=True))
    op.add_column("send_ledger", sa.Column("thread_id", sa.String(length=300), nullable=True))
    op.add_column("send_ledger", sa.Column("rfc_message_id", sa.String(length=300), nullable=True))
    op.create_index(op.f("ix_send_ledger_thread_id"), "send_ledger", ["thread_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_send_ledger_thread_id"), table_name="send_ledger")
    op.drop_column("send_ledger", "rfc_message_id")
    op.drop_column("send_ledger", "thread_id")
    op.drop_column("sales_segments", "last_result")
    op.drop_column("sales_segments", "last_searched_at")
    op.drop_column("sales_segments", "next_query")
    op.drop_column("sales_accounts", "research_note")
    op.drop_column("sales_accounts", "researched_at")
    op.drop_constraint(
        "outreach_messages_campaign_recipient_id_fkey", "outreach_messages", type_="foreignkey"
    )
    op.drop_index(
        op.f("ix_outreach_messages_campaign_recipient_id"), table_name="outreach_messages"
    )
    op.drop_column("outreach_messages", "campaign_position")
    op.drop_column("outreach_messages", "campaign_recipient_id")
    op.drop_column("investor_people", "email_invalid_at")
    op.drop_column("investor_people", "lawful_basis_note")
    op.drop_column("investor_people", "lawful_basis")
    op.drop_column("investor_people", "last_verified_on")
    op.drop_column("investor_people", "evidence")
    op.drop_column("investor_people", "source_url")
    op.drop_column("investor_firms", "confidence")
    op.drop_column("investor_firms", "last_verified_on")
    op.drop_column("investor_firms", "evidence")
    op.drop_column("investor_firms", "source_url")
    op.drop_column("fundraising_rounds", "country")
    op.drop_column("fundraising_rounds", "sectors")
    op.drop_column("commitments", "bank_reference")
    op.drop_column("commitments", "agreement")
    op.drop_index(op.f("ix_data_room_views_link_id"), table_name="data_room_views")
    op.drop_table("data_room_views")
    op.drop_index(op.f("ix_data_room_link_files_link_id"), table_name="data_room_link_files")
    op.drop_table("data_room_link_files")
    op.drop_index(op.f("ix_investor_activities_target_id"), table_name="investor_activities")
    op.drop_index(op.f("ix_investor_activities_person_id"), table_name="investor_activities")
    op.drop_index(op.f("ix_investor_activities_firm_id"), table_name="investor_activities")
    op.drop_table("investor_activities")
    op.drop_index(op.f("ix_data_room_links_target_id"), table_name="data_room_links")
    op.drop_table("data_room_links")
    op.drop_index(op.f("ix_campaign_recipients_state"), table_name="campaign_recipients")
    op.drop_index(op.f("ix_campaign_recipients_person_id"), table_name="campaign_recipients")
    op.drop_index(op.f("ix_campaign_recipients_contact_id"), table_name="campaign_recipients")
    op.drop_index(op.f("ix_campaign_recipients_campaign_id"), table_name="campaign_recipients")
    op.drop_table("campaign_recipients")
    op.drop_index(op.f("ix_sales_account_findings_account_id"), table_name="sales_account_findings")
    op.drop_table("sales_account_findings")
    op.drop_index(op.f("ix_grant_expenses_application_id"), table_name="grant_expenses")
    op.drop_table("grant_expenses")
    op.drop_index(op.f("ix_grant_requirements_application_id"), table_name="grant_requirements")
    op.drop_table("grant_requirements")
    op.drop_index(op.f("ix_grant_milestones_application_id"), table_name="grant_milestones")
    op.drop_table("grant_milestones")
    op.drop_index(op.f("ix_grant_budget_lines_application_id"), table_name="grant_budget_lines")
    op.drop_table("grant_budget_lines")
    op.drop_index(op.f("ix_campaign_steps_campaign_id"), table_name="campaign_steps")
    op.drop_table("campaign_steps")
    op.drop_index(op.f("ix_grant_applications_state"), table_name="grant_applications")
    op.drop_index(op.f("ix_grant_applications_opportunity_id"), table_name="grant_applications")
    op.drop_index(op.f("ix_grant_applications_closes_on"), table_name="grant_applications")
    op.drop_table("grant_applications")
    op.drop_index(op.f("ix_campaigns_state"), table_name="campaigns")
    op.drop_index(op.f("ix_campaigns_audience"), table_name="campaigns")
    op.drop_table("campaigns")
    op.drop_table("data_room_files")
