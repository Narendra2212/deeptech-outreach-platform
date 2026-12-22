"""Identity, permissions, audit, approvals, tasks, B2B sales and ERP links.

Also widens the send ledger's uniqueness from recipient to (recipient, step),
so a sales follow-up is possible while the same step still cannot repeat.
Downgrading fails if any follow-up has been sent, which is right: the old
constraint cannot describe that history.

Revision ID: 20261222_05
Revises: 20261220_04
"""

import sqlalchemy as sa
from alembic import op

revision = "20261222_05"
down_revision = "20261220_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_policies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("min_amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("approvals_required", sa.Integer(), nullable=False),
        sa.Column("allow_self_approval", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(length=320), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("action", "min_amount", name="uq_policy_action_amount"),
    )
    op.create_index(
        op.f("ix_approval_policies_action"), "approval_policies", ["action"], unique=False
    )
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("permission", sa.String(length=100), nullable=False),
        sa.Column("subject_type", sa.String(length=80), nullable=False),
        sa.Column("subject_id", sa.String(length=140), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "pending",
                "approved",
                "rejected",
                "cancelled",
                "superseded",
                "executed",
                name="approvalstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("requested_by", sa.String(length=320), nullable=False),
        sa.Column("approvals_required", sa.Integer(), nullable=False),
        sa.Column("allow_self_approval", sa.Boolean(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_approval_requests_action"), "approval_requests", ["action"], unique=False
    )
    op.create_index(
        op.f("ix_approval_requests_state"), "approval_requests", ["state"], unique=False
    )
    op.create_index(
        "ix_approval_subject",
        "approval_requests",
        ["subject_type", "subject_id", "state"],
        unique=False,
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("actor", sa.String(length=320), nullable=False),
        sa.Column("actor_verified", sa.Boolean(), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False),
        sa.Column("entity_id", sa.String(length=140), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_entity", "audit_events", ["entity_type", "entity_id", "occurred_at"], unique=False
    )
    op.create_index(op.f("ix_audit_events_action"), "audit_events", ["action"], unique=False)
    op.create_index(op.f("ix_audit_events_actor"), "audit_events", ["actor"], unique=False)
    op.create_index(
        op.f("ix_audit_events_occurred_at"), "audit_events", ["occurred_at"], unique=False
    )
    op.create_table(
        "company_capabilities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("verified_by", sa.String(length=320), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "erp_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False),
        sa.Column("entity_id", sa.String(length=140), nullable=False),
        sa.Column("doctype", sa.String(length=140), nullable=False),
        sa.Column("docname", sa.String(length=140), nullable=False),
        sa.Column("linked_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("doctype", "docname", name="uq_erp_document"),
        sa.UniqueConstraint("entity_type", "entity_id", "doctype", name="uq_erp_link"),
    )
    op.create_table(
        "sales_products",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("is_service", sa.Boolean(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(length=40), nullable=False),
        sa.Column("hsn_sac", sa.String(length=8), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("list_price", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("floor_price", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("tax_rate", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sku"),
    )
    op.create_table(
        "sales_qualification_weights",
        sa.Column(
            "criterion",
            sa.Enum(
                "industry",
                "application",
                "use_case",
                "project_value",
                "geography",
                "procurement_readiness",
                "technical_feasibility",
                "procurement_cycle",
                "budget_evidence",
                "decision_maker_access",
                "strategic_importance",
                "conversion_probability",
                name="criterion",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(length=320), nullable=False),
        sa.CheckConstraint("weight >= 0", name="ck_weight_not_negative"),
        sa.PrimaryKeyConstraint("criterion"),
    )
    op.create_table(
        "sales_segments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("application", sa.String(length=300), nullable=False),
        sa.Column("search_terms", sa.JSON(), nullable=False),
        sa.Column("geographies", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "tenders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reference", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("buyer", sa.String(length=300), nullable=False),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("estimated_value", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("emd_amount", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("tender_fee", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("bid_security", sa.Text(), nullable=True),
        sa.Column("submission_route", sa.Text(), nullable=True),
        sa.Column("clarification_by", sa.Date(), nullable=True),
        sa.Column("closes_on", sa.Date(), nullable=True),
        sa.Column("award_information", sa.Text(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "identified",
                "assessed",
                "bidding",
                "not_bidding",
                "submitted",
                "awarded",
                "not_awarded",
                name="tenderstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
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
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("buyer", "reference", name="uq_tender_reference"),
    )
    op.create_index(op.f("ix_tenders_closes_on"), "tenders", ["closes_on"], unique=False)
    op.create_index(op.f("ix_tenders_state"), "tenders", ["state"], unique=False)
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("password_hash", sa.String(length=300), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("failed_logins", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.Integer(), nullable=False),
        sa.Column("decided_by", sa.String(length=320), nullable=False),
        sa.Column("approved", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["request_id"], ["approval_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id", "decided_by", name="uq_decision_once"),
    )
    op.create_index(
        op.f("ix_approval_decisions_request_id"), "approval_decisions", ["request_id"], unique=False
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "dedupe_key", name="uq_notification_once"),
    )
    op.create_index("ix_notification_unread", "notifications", ["user_id", "read_at"], unique=False)
    op.create_index(op.f("ix_notifications_user_id"), "notifications", ["user_id"], unique=False)
    op.create_table(
        "sales_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("normalized_name", sa.String(length=300), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=True),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "prospect",
                "customer",
                "distributor",
                "integrator",
                "partner",
                "public_buyer",
                name="accountkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("segment_id", sa.Integer(), nullable=True),
        sa.Column("industry", sa.String(length=200), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=True),
        sa.Column("region", sa.String(length=100), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("gstin", sa.String(length=15), nullable=True),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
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
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_id"], ["sales_accounts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["segment_id"], ["sales_segments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("domain"),
    )
    op.create_index(op.f("ix_sales_accounts_kind"), "sales_accounts", ["kind"], unique=False)
    op.create_index(
        op.f("ix_sales_accounts_normalized_name"),
        "sales_accounts",
        ["normalized_name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sales_accounts_owner_id"), "sales_accounts", ["owner_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_accounts_parent_id"), "sales_accounts", ["parent_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_accounts_segment_id"), "sales_accounts", ["segment_id"], unique=False
    )
    op.create_table(
        "sales_product_claims",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("verified_by", sa.String(length=320), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["sales_products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_sales_product_claims_product_id"),
        "sales_product_claims",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "tender_requirements",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tender_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "eligibility",
                "technical",
                "financial",
                "document",
                name="requirementkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False),
        sa.Column("capability_id", sa.Integer(), nullable=True),
        sa.Column("ruled_out", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["capability_id"], ["company_capabilities.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["tender_id"], ["tenders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_tender_requirements_tender_id"), "tender_requirements", ["tender_id"], unique=False
    )
    op.create_table(
        "user_roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("granted_by", sa.String(length=320), nullable=False),
        sa.Column("granted_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "role", name="uq_user_role"),
    )
    op.create_index(op.f("ix_user_roles_user_id"), "user_roles", ["user_id"], unique=False)
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False)
    op.create_table(
        "work_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "backlog",
                "ready",
                "in_progress",
                "blocked",
                "review",
                "completed",
                "cancelled",
                name="workstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column(
            "priority",
            sa.Enum(
                "low",
                "medium",
                "high",
                "critical",
                name="workpriority",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("subject_type", sa.String(length=80), nullable=True),
        sa.Column("subject_id", sa.String(length=140), nullable=True),
        sa.Column("acceptance_criteria", sa.Text(), nullable=True),
        sa.Column("completion_evidence", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=320), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignee_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index(op.f("ix_work_items_assignee_id"), "work_items", ["assignee_id"], unique=False)
    op.create_index(op.f("ix_work_items_due_at"), "work_items", ["due_at"], unique=False)
    op.create_index(op.f("ix_work_items_kind"), "work_items", ["kind"], unique=False)
    op.create_index(op.f("ix_work_items_state"), "work_items", ["state"], unique=False)
    op.create_index("ix_work_subject", "work_items", ["subject_type", "subject_id"], unique=False)
    op.create_table(
        "sales_contacts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("department", sa.String(length=200), nullable=True),
        sa.Column(
            "buying_role",
            sa.Enum(
                "unknown",
                "decision_maker",
                "procurement",
                "technical_evaluator",
                "user",
                "influencer",
                "gatekeeper",
                name="buyingrole",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=40), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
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
            nullable=False,
        ),
        sa.Column("lawful_basis_note", sa.Text(), nullable=True),
        sa.Column("email_invalid_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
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
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["account_id"], ["sales_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "email", name="uq_contact_account_email"),
    )
    op.create_index(
        op.f("ix_sales_contacts_account_id"), "sales_contacts", ["account_id"], unique=False
    )
    op.create_index(op.f("ix_sales_contacts_email"), "sales_contacts", ["email"], unique=False)
    op.create_table(
        "sales_leads",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("use_case", sa.Text(), nullable=True),
        sa.Column(
            "stage",
            sa.Enum(
                "discovered",
                "enriched",
                "qualified",
                "contacted",
                "engaged",
                "converted",
                "lost",
                "nurture",
                name="leadstage",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("estimated_value", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("confirmed_budget", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("budget_evidence", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("score_detail", sa.JSON(), nullable=True),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column("next_follow_up_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("last_verified_on", sa.Date(), nullable=True),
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
            nullable=False,
        ),
        sa.CheckConstraint(
            "confirmed_budget IS NULL OR budget_evidence IS NOT NULL",
            name="ck_lead_budget_evidenced",
        ),
        sa.ForeignKeyConstraint(["account_id"], ["sales_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sales_leads_account_id"), "sales_leads", ["account_id"], unique=False)
    op.create_index(op.f("ix_sales_leads_owner_id"), "sales_leads", ["owner_id"], unique=False)
    op.create_index(op.f("ix_sales_leads_score"), "sales_leads", ["score"], unique=False)
    op.create_index(op.f("ix_sales_leads_stage"), "sales_leads", ["stage"], unique=False)
    op.create_table(
        "sales_lead_assessments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lead_id", sa.Integer(), nullable=False),
        sa.Column(
            "criterion",
            sa.Enum(
                "industry",
                "application",
                "use_case",
                "project_value",
                "geography",
                "procurement_readiness",
                "technical_feasibility",
                "procurement_cycle",
                "budget_evidence",
                "decision_maker_access",
                "strategic_importance",
                "conversion_probability",
                name="criterion",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("assessed_by", sa.String(length=320), nullable=False),
        sa.Column("assessed_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("rating BETWEEN 0 AND 5", name="ck_assessment_rating"),
        sa.ForeignKeyConstraint(["lead_id"], ["sales_leads.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lead_id", "criterion", name="uq_assessment_once"),
    )
    op.create_index(
        op.f("ix_sales_lead_assessments_lead_id"),
        "sales_lead_assessments",
        ["lead_id"],
        unique=False,
    )
    op.create_table(
        "sales_opportunities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("lead_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column(
            "stage",
            sa.Enum(
                "discovery_meeting",
                "technical_evaluation",
                "pilot_proposal",
                "commercial_proposal",
                "negotiation",
                "won",
                "lost",
                "nurture",
                name="opportunitystage",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("expected_value", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("confirmed_budget", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("probability", sa.Integer(), nullable=False),
        sa.Column("expected_close_on", sa.Date(), nullable=True),
        sa.Column("requirements", sa.Text(), nullable=True),
        sa.Column("competitors", sa.Text(), nullable=True),
        sa.Column("pilot_requirements", sa.Text(), nullable=True),
        sa.Column("site_survey", sa.Text(), nullable=True),
        sa.Column(
            "feasibility",
            sa.Enum(
                "not_assessed",
                "feasible",
                "feasible_with_work",
                "not_feasible",
                name="feasibility",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("feasibility_note", sa.Text(), nullable=True),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column("closed_on", sa.Date(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("probability BETWEEN 0 AND 100", name="ck_opportunity_probability"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["sales_accounts.id"],
        ),
        sa.ForeignKeyConstraint(["lead_id"], ["sales_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lead_id"),
    )
    op.create_index(
        op.f("ix_sales_opportunities_account_id"),
        "sales_opportunities",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sales_opportunities_owner_id"), "sales_opportunities", ["owner_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_opportunities_stage"), "sales_opportunities", ["stage"], unique=False
    )
    op.create_table(
        "sales_activities",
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
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=True),
        sa.Column("lead_id", sa.Integer(), nullable=True),
        sa.Column("opportunity_id", sa.Integer(), nullable=True),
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
        sa.ForeignKeyConstraint(["account_id"], ["sales_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["sales_contacts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["lead_id"], ["sales_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["opportunity_id"], ["sales_opportunities.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_id"),
    )
    op.create_index(
        "ix_activity_timeline", "sales_activities", ["account_id", "occurred_at"], unique=False
    )
    op.create_index(
        op.f("ix_sales_activities_lead_id"), "sales_activities", ["lead_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_activities_opportunity_id"),
        "sales_activities",
        ["opportunity_id"],
        unique=False,
    )
    op.create_table(
        "sales_documents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("number", sa.String(length=40), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "product_proposal",
                "technical_proposal",
                "commercial_proposal",
                "scope_of_work",
                "pilot_proposal",
                "proof_of_concept",
                "quotation",
                "statement_of_work",
                "service_proposal",
                "distributor_agreement",
                name="documentkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("opportunity_id", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "draft",
                "pending_approval",
                "issued",
                "accepted",
                "declined",
                "superseded",
                name="documentstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("revises_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("exclusions", sa.Text(), nullable=True),
        sa.Column("payment_terms", sa.Text(), nullable=True),
        sa.Column("delivery_estimate", sa.Text(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("net_total", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("tax_total", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("grand_total", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("created_by", sa.String(length=320), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["sales_opportunities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["revises_id"],
            ["sales_documents.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("number"),
    )
    op.create_index(
        op.f("ix_sales_documents_opportunity_id"),
        "sales_documents",
        ["opportunity_id"],
        unique=False,
    )
    op.create_index(op.f("ix_sales_documents_state"), "sales_documents", ["state"], unique=False)
    op.create_table(
        "customer_orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("opportunity_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("po_number", sa.String(length=100), nullable=False),
        sa.Column("po_date", sa.Date(), nullable=False),
        sa.Column("po_evidence", sa.String(length=1000), nullable=False),
        sa.Column("deliver_by", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "recorded",
                "confirmed",
                "delivered",
                "accepted",
                "cancelled",
                name="orderstate",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("acceptance_evidence", sa.Text(), nullable=True),
        sa.Column("satisfaction", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["sales_accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["sales_documents.id"],
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["sales_opportunities.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "po_number", name="uq_order_account_po"),
        sa.UniqueConstraint("document_id"),
    )
    op.create_index(
        op.f("ix_customer_orders_account_id"), "customer_orders", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_customer_orders_opportunity_id"),
        "customer_orders",
        ["opportunity_id"],
        unique=False,
    )
    op.create_index(op.f("ix_customer_orders_state"), "customer_orders", ["state"], unique=False)
    op.create_table(
        "sales_document_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=40), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("discount_percent", sa.Numeric(precision=7, scale=4), nullable=False),
        sa.Column("tax_rate", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("net_amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=20, scale=2), nullable=False),
        sa.CheckConstraint("discount_percent BETWEEN 0 AND 100", name="ck_line_discount"),
        sa.CheckConstraint("quantity > 0", name="ck_line_quantity"),
        sa.ForeignKeyConstraint(["document_id"], ["sales_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["sales_products.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_sales_document_lines_document_id"),
        "sales_document_lines",
        ["document_id"],
        unique=False,
    )
    op.add_column("outreach_messages", sa.Column("sales_contact_id", sa.Integer(), nullable=True))
    op.add_column("outreach_messages", sa.Column("sales_lead_id", sa.Integer(), nullable=True))
    op.add_column(
        "outreach_messages",
        sa.Column("sequence_step", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_index(
        op.f("ix_outreach_messages_sales_contact_id"),
        "outreach_messages",
        ["sales_contact_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outreach_messages_sales_lead_id"),
        "outreach_messages",
        ["sales_lead_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_message_sales_contact",
        "outreach_messages",
        "sales_contacts",
        ["sales_contact_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_message_sales_lead",
        "outreach_messages",
        "sales_leads",
        ["sales_lead_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "send_ledger", sa.Column("sequence_step", sa.Integer(), server_default="1", nullable=False)
    )
    op.drop_constraint(op.f("uq_send_ledger_recipient_once"), "send_ledger", type_="unique")
    op.create_unique_constraint(
        "uq_send_ledger_recipient_step", "send_ledger", ["recipient_normalized", "sequence_step"]
    )
    # The audit trail is append-only by construction, not by convention.
    op.execute("""
        CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """)
    op.execute(
        "CREATE TRIGGER audit_events_guard BEFORE UPDATE OR DELETE ON audit_events "
        "FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()"
    )


def downgrade() -> None:
    op.drop_constraint("uq_send_ledger_recipient_step", "send_ledger", type_="unique")
    op.create_unique_constraint(
        op.f("uq_send_ledger_recipient_once"),
        "send_ledger",
        ["recipient_normalized"],
        postgresql_nulls_not_distinct=False,
    )
    op.drop_column("send_ledger", "sequence_step")
    op.drop_constraint("fk_message_sales_lead", "outreach_messages", type_="foreignkey")
    op.drop_constraint("fk_message_sales_contact", "outreach_messages", type_="foreignkey")
    op.drop_index(op.f("ix_outreach_messages_sales_lead_id"), table_name="outreach_messages")
    op.drop_index(op.f("ix_outreach_messages_sales_contact_id"), table_name="outreach_messages")
    op.drop_column("outreach_messages", "sequence_step")
    op.drop_column("outreach_messages", "sales_lead_id")
    op.drop_column("outreach_messages", "sales_contact_id")
    op.drop_index(op.f("ix_sales_document_lines_document_id"), table_name="sales_document_lines")
    op.drop_table("sales_document_lines")
    op.drop_index(op.f("ix_customer_orders_state"), table_name="customer_orders")
    op.drop_index(op.f("ix_customer_orders_opportunity_id"), table_name="customer_orders")
    op.drop_index(op.f("ix_customer_orders_account_id"), table_name="customer_orders")
    op.drop_table("customer_orders")
    op.drop_index(op.f("ix_sales_documents_state"), table_name="sales_documents")
    op.drop_index(op.f("ix_sales_documents_opportunity_id"), table_name="sales_documents")
    op.drop_table("sales_documents")
    op.drop_index(op.f("ix_sales_activities_opportunity_id"), table_name="sales_activities")
    op.drop_index(op.f("ix_sales_activities_lead_id"), table_name="sales_activities")
    op.drop_index("ix_activity_timeline", table_name="sales_activities")
    op.drop_table("sales_activities")
    op.drop_index(op.f("ix_sales_opportunities_stage"), table_name="sales_opportunities")
    op.drop_index(op.f("ix_sales_opportunities_owner_id"), table_name="sales_opportunities")
    op.drop_index(op.f("ix_sales_opportunities_account_id"), table_name="sales_opportunities")
    op.drop_table("sales_opportunities")
    op.drop_index(op.f("ix_sales_lead_assessments_lead_id"), table_name="sales_lead_assessments")
    op.drop_table("sales_lead_assessments")
    op.drop_index(op.f("ix_sales_leads_stage"), table_name="sales_leads")
    op.drop_index(op.f("ix_sales_leads_score"), table_name="sales_leads")
    op.drop_index(op.f("ix_sales_leads_owner_id"), table_name="sales_leads")
    op.drop_index(op.f("ix_sales_leads_account_id"), table_name="sales_leads")
    op.drop_table("sales_leads")
    op.drop_index(op.f("ix_sales_contacts_email"), table_name="sales_contacts")
    op.drop_index(op.f("ix_sales_contacts_account_id"), table_name="sales_contacts")
    op.drop_table("sales_contacts")
    op.drop_index("ix_work_subject", table_name="work_items")
    op.drop_index(op.f("ix_work_items_state"), table_name="work_items")
    op.drop_index(op.f("ix_work_items_kind"), table_name="work_items")
    op.drop_index(op.f("ix_work_items_due_at"), table_name="work_items")
    op.drop_index(op.f("ix_work_items_assignee_id"), table_name="work_items")
    op.drop_table("work_items")
    op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_index(op.f("ix_user_roles_user_id"), table_name="user_roles")
    op.drop_table("user_roles")
    op.drop_index(op.f("ix_tender_requirements_tender_id"), table_name="tender_requirements")
    op.drop_table("tender_requirements")
    op.drop_index(op.f("ix_sales_product_claims_product_id"), table_name="sales_product_claims")
    op.drop_table("sales_product_claims")
    op.drop_index(op.f("ix_sales_accounts_segment_id"), table_name="sales_accounts")
    op.drop_index(op.f("ix_sales_accounts_parent_id"), table_name="sales_accounts")
    op.drop_index(op.f("ix_sales_accounts_owner_id"), table_name="sales_accounts")
    op.drop_index(op.f("ix_sales_accounts_normalized_name"), table_name="sales_accounts")
    op.drop_index(op.f("ix_sales_accounts_kind"), table_name="sales_accounts")
    op.drop_table("sales_accounts")
    op.drop_index(op.f("ix_notifications_user_id"), table_name="notifications")
    op.drop_index("ix_notification_unread", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(op.f("ix_approval_decisions_request_id"), table_name="approval_decisions")
    op.drop_table("approval_decisions")
    op.drop_table("users")
    op.drop_index(op.f("ix_tenders_state"), table_name="tenders")
    op.drop_index(op.f("ix_tenders_closes_on"), table_name="tenders")
    op.drop_table("tenders")
    op.drop_table("sales_segments")
    op.drop_table("sales_qualification_weights")
    op.drop_table("sales_products")
    op.drop_table("erp_links")
    op.drop_table("company_capabilities")
    op.drop_index(op.f("ix_audit_events_occurred_at"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_actor"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_action"), table_name="audit_events")
    op.drop_index("ix_audit_entity", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_approval_subject", table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_state"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_action"), table_name="approval_requests")
    op.drop_table("approval_requests")
    op.drop_index(op.f("ix_approval_policies_action"), table_name="approval_policies")
    op.drop_table("approval_policies")
    op.execute("DROP FUNCTION IF EXISTS audit_events_append_only()")
