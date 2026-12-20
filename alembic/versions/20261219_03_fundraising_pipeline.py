"""Add the fundraising pipeline: rounds, targets, evidence, outreach controls.

Ported from outreachr @ 203b66ad (Apache-2.0),
``packages/core/src/migrations.ts``. Upstream is SQLite and enforces its send
safety rules with triggers; those invariants live in ``src/outreach/sending.py``
here because the target is PostgreSQL. The schema-level guarantees that do carry
over are preserved: one send-ledger row per message, and a unique constraint on
the normalised recipient so a recipient can be sent to at most once.

Enum types are created with ``checkfirst=True`` because ``investmentstage`` is
shared with the pre-existing ``opportunities`` and ``startups`` tables, which are
still created by ``Base.metadata.create_all`` rather than by a migration. See
the scope note in ``20261219_01``.

Revision ID: 20261219_03
Revises: 20261219_02
Create Date: 2026-12-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261219_03"
down_revision = "20261219_02"
branch_labels = None
depends_on = None

_ENUMS = (
    postgresql.ENUM(
        "PRE_SEED", "SEED", "SERIES_A", "SERIES_B", "SERIES_C", "GROWTH",
        "LATE_STAGE", name="investmentstage",
    ),
    postgresql.ENUM("PLANNING", "ACTIVE", "PAUSED", "CLOSED", name="roundstatus"),
    postgresql.ENUM(
        "RESEARCH", "QUALIFIED", "INTRO_REQUESTED", "READY_TO_CONTACT", "CONTACTED",
        "MEETING", "DILIGENCE", "PARTNER_MEETING", "TERM_SHEET", "PASSED",
        "COMMITTED", name="targetstage",
    ),
    postgresql.ENUM(
        "DRAFT", "APPROVED", "RESERVED", "SENT", "FAILED_SAFE", "CANCELLED",
        name="messagestate",
    ),
    postgresql.ENUM("ACTIVE", "USED", "REVOKED", "EXPIRED", name="approvalstatus"),
    postgresql.ENUM(
        "GLOBAL", "EMAIL", "DOMAIN", "PERSON", "FIRM", name="suppressionscope"
    ),
    postgresql.ENUM(
        "FOUNDER", "UNSUBSCRIBE", "BOUNCE", "COMPLAINT", "POLICY", "IMPORT",
        name="suppressionsource",
    ),
    postgresql.ENUM(
        "RESERVED", "DISPATCHING", "SENT", "AMBIGUOUS", "FAILED_PRE_DISPATCH",
        name="dispatchstatus",
    ),
    postgresql.ENUM("ASSERTED", "VERIFIED", "DISPUTED", "STALE", name="claimstatus"),
    postgresql.ENUM(
        "ALLOWED", "ATTRIBUTION_REQUIRED", "UNKNOWN", "PROHIBITED",
        name="redistributionstatus",
    ),
    postgresql.ENUM("TENTATIVE", "CONFIRMED", "CANCELLED", name="meetingstatus"),
    postgresql.ENUM("OPEN", "DONE", "CANCELLED", name="taskstatus"),
    postgresql.ENUM(
        "SOFT_CIRCLED", "VERBAL", "SIGNED", "WIRED", "WITHDRAWN",
        name="commitmentstatus",
    ),
)

# Dropped in reverse dependency order.
_TABLES = (
    "fundraising_tasks",
    "commitments",
    "diligence_requests",
    "investor_meetings",
    "send_ledger",
    "suppressions",
    "outreach_approvals",
    "outreach_messages",
    "warm_introductions",
    "pipeline_events",
    "investor_targets",
    "research_claims",
    "research_sources",
    "investor_people",
    "investor_firms",
    "fundraising_rounds",
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum in _ENUMS:
        enum.create(bind, checkfirst=True)

    op.create_table(
        "fundraising_rounds",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("stage", postgresql.ENUM(name="investmentstage", create_type=False), nullable=False),
        sa.Column("status", postgresql.ENUM(name="roundstatus", create_type=False), nullable=False),
        sa.Column("target_amount", sa.Numeric(20, 2), nullable=True),
        sa.Column("minimum_check", sa.Numeric(20, 2), nullable=True),
        sa.Column("maximum_check", sa.Numeric(20, 2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("thesis", sa.Text(), nullable=True),
        sa.Column("opened_on", sa.Date(), nullable=True),
        sa.Column("closed_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_round_status_stage", "fundraising_rounds", ["status", "stage"], unique=False)
    op.create_index("ix_fundraising_rounds_id", "fundraising_rounds", ["id"], unique=False)
    op.create_index("ix_fundraising_rounds_status", "fundraising_rounds", ["status"], unique=False)

    op.create_table(
        "investor_firms",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("normalized_name", sa.String(length=500), nullable=False),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("investor_type", sa.String(length=100), nullable=False),
        sa.Column("headquarters", sa.String(length=300), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("investor_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["investor_id"], ["investors.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_firm_type", "investor_firms", ["investor_type"], unique=False)
    op.create_index("ix_investor_firms_id", "investor_firms", ["id"], unique=False)
    op.create_index("ix_investor_firms_investor_id", "investor_firms", ["investor_id"], unique=False)
    op.create_index("ix_investor_firms_normalized_name", "investor_firms", ["normalized_name"], unique=False)

    op.create_table(
        "investor_people",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("firm_id", sa.Integer(), nullable=True),
        sa.Column("full_name", sa.String(length=300), nullable=False),
        sa.Column("normalized_name", sa.String(length=300), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=200), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("work_email", sa.String(length=300), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("is_investor", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["firm_id"], ["investor_firms.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_person_firm_name", "investor_people", ["firm_id", "normalized_name"], unique=False)
    op.create_index("ix_investor_people_firm_id", "investor_people", ["firm_id"], unique=False)
    op.create_index("ix_investor_people_id", "investor_people", ["id"], unique=False)
    op.create_index("ix_investor_people_normalized_name", "investor_people", ["normalized_name"], unique=False)
    op.create_index("ix_investor_people_work_email", "investor_people", ["work_email"], unique=False)

    op.create_table(
        "research_sources",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("canonical_url", sa.String(length=1000), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("publisher", sa.String(length=300), nullable=True),
        sa.Column("source_type", sa.String(length=100), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(), nullable=False),
        sa.Column("published_on", sa.Date(), nullable=True),
        sa.Column("rights_class", sa.String(length=100), nullable=False),
        sa.Column("redistribution_status", postgresql.ENUM(name="redistributionstatus", create_type=False), nullable=False),
        sa.Column("attribution", sa.Text(), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_research_sources_canonical_url", "research_sources", ["canonical_url"], unique=True)
    op.create_index("ix_research_sources_id", "research_sources", ["id"], unique=False)
    op.create_index("ix_research_sources_redistribution_status", "research_sources", ["redistribution_status"], unique=False)

    op.create_table(
        "research_claims",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=20), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(length=100), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=True),
        sa.Column("confidence", sa.Numeric(12, 8), nullable=True),
        sa.Column("observed_at", sa.DateTime(), nullable=True),
        sa.Column("status", postgresql.ENUM(name="claimstatus", create_type=False), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["research_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_claim_entity", "research_claims", ["entity_type", "entity_id", "field"], unique=False)
    op.create_index("ix_research_claims_id", "research_claims", ["id"], unique=False)
    op.create_index("ix_research_claims_source_id", "research_claims", ["source_id"], unique=False)
    op.create_index("ix_research_claims_status", "research_claims", ["status"], unique=False)

    op.create_table(
        "investor_targets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("firm_id", sa.Integer(), nullable=True),
        sa.Column("person_id", sa.Integer(), nullable=True),
        sa.Column("stage", postgresql.ENUM(name="targetstage", create_type=False), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("fit_score", sa.Numeric(6, 2), nullable=True),
        sa.Column("fit_rationale", sa.Text(), nullable=True),
        sa.Column("owner_note", sa.Text(), nullable=True),
        sa.Column("next_action_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["firm_id"], ["investor_firms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["person_id"], ["investor_people.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("round_id", "firm_id", "person_id", name="uq_target_round_entity"),
    )
    op.create_index("idx_target_round_stage", "investor_targets", ["round_id", "stage", "priority"], unique=False)
    op.create_index("ix_investor_targets_firm_id", "investor_targets", ["firm_id"], unique=False)
    op.create_index("ix_investor_targets_id", "investor_targets", ["id"], unique=False)
    op.create_index("ix_investor_targets_person_id", "investor_targets", ["person_id"], unique=False)
    op.create_index("ix_investor_targets_round_id", "investor_targets", ["round_id"], unique=False)
    op.create_index("ix_investor_targets_stage", "investor_targets", ["stage"], unique=False)

    op.create_table(
        "pipeline_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("from_stage", postgresql.ENUM(name="targetstage", create_type=False), nullable=True),
        sa.Column("to_stage", postgresql.ENUM(name="targetstage", create_type=False), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(length=200), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_pipeline_event_target", "pipeline_events", ["target_id", "occurred_at"], unique=False)
    op.create_index("ix_pipeline_events_id", "pipeline_events", ["id"], unique=False)
    op.create_index("ix_pipeline_events_occurred_at", "pipeline_events", ["occurred_at"], unique=False)
    op.create_index("ix_pipeline_events_target_id", "pipeline_events", ["target_id"], unique=False)

    op.create_table(
        "warm_introductions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("connector_name", sa.String(length=300), nullable=False),
        sa.Column("connector_email", sa.String(length=300), nullable=True),
        sa.Column("relationship_note", sa.Text(), nullable=True),
        sa.Column("strength", sa.Integer(), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=True),
        sa.Column("introduced_at", sa.DateTime(), nullable=True),
        sa.Column("declined_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_intro_target", "warm_introductions", ["target_id"], unique=False)
    op.create_index("ix_warm_introductions_id", "warm_introductions", ["id"], unique=False)
    op.create_index("ix_warm_introductions_target_id", "warm_introductions", ["target_id"], unique=False)

    op.create_table(
        "outreach_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("recipient_person_id", sa.Integer(), nullable=True),
        sa.Column("recipient_address", sa.String(length=300), nullable=False),
        sa.Column("recipient_normalized", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("attachments", sa.JSON(), nullable=True),
        sa.Column("state", postgresql.ENUM(name="messagestate", create_type=False), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recipient_person_id"], ["investor_people.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_message_state_target", "outreach_messages", ["state", "target_id"], unique=False)
    op.create_index("ix_outreach_messages_id", "outreach_messages", ["id"], unique=False)
    op.create_index("ix_outreach_messages_recipient_normalized", "outreach_messages", ["recipient_normalized"], unique=False)
    op.create_index("ix_outreach_messages_recipient_person_id", "outreach_messages", ["recipient_person_id"], unique=False)
    op.create_index("ix_outreach_messages_state", "outreach_messages", ["state"], unique=False)
    op.create_index("ix_outreach_messages_target_id", "outreach_messages", ["target_id"], unique=False)

    op.create_table(
        "outreach_approvals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("approved_by", sa.String(length=200), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("status", postgresql.ENUM(name="approvalstatus", create_type=False), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["message_id"], ["outreach_messages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_approval_message_hash", "outreach_approvals", ["message_id", "content_sha256"], unique=False)
    op.create_index("ix_outreach_approvals_content_sha256", "outreach_approvals", ["content_sha256"], unique=False)
    op.create_index("ix_outreach_approvals_id", "outreach_approvals", ["id"], unique=False)
    op.create_index("ix_outreach_approvals_message_id", "outreach_approvals", ["message_id"], unique=False)
    op.create_index("ix_outreach_approvals_status", "outreach_approvals", ["status"], unique=False)

    op.create_table(
        "suppressions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", postgresql.ENUM(name="suppressionscope", create_type=False), nullable=False),
        sa.Column("value", sa.String(length=500), nullable=False),
        sa.Column("normalized_value", sa.String(length=500), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source", postgresql.ENUM(name="suppressionsource", create_type=False), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "normalized_value", name="uq_suppression_scope_value"),
    )
    op.create_index("idx_suppression_lookup", "suppressions", ["active", "scope", "normalized_value"], unique=False)
    op.create_index("ix_suppressions_active", "suppressions", ["active"], unique=False)
    op.create_index("ix_suppressions_id", "suppressions", ["id"], unique=False)
    op.create_index("ix_suppressions_normalized_value", "suppressions", ["normalized_value"], unique=False)
    op.create_index("ix_suppressions_scope", "suppressions", ["scope"], unique=False)

    op.create_table(
        "send_ledger",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("approval_id", sa.Integer(), nullable=False),
        sa.Column("approval_sha256", sa.String(length=64), nullable=False),
        sa.Column("recipient_person_id", sa.Integer(), nullable=True),
        sa.Column("recipient_address", sa.String(length=300), nullable=False),
        sa.Column("recipient_normalized", sa.String(length=300), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("provider_message_id", sa.String(length=300), nullable=True),
        sa.Column("dispatch_status", postgresql.ENUM(name="dispatchstatus", create_type=False), nullable=False),
        sa.Column("reserved_at", sa.DateTime(), nullable=False),
        sa.Column("dispatch_started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["message_id"], ["outreach_messages.id"]),
        sa.ForeignKeyConstraint(["recipient_person_id"], ["investor_people.id"]),
        sa.ForeignKeyConstraint(["approval_id"], ["outreach_approvals.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("recipient_normalized", name="uq_send_ledger_recipient_once"),
        sa.UniqueConstraint("message_id", name="None"),
    )
    op.create_index("idx_send_ledger_status", "send_ledger", ["dispatch_status", "reserved_at"], unique=False)
    op.create_index("ix_send_ledger_id", "send_ledger", ["id"], unique=False)

    op.create_table(
        "investor_meetings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("external_calendar_id", sa.String(length=300), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("location", sa.String(length=500), nullable=True),
        sa.Column("attendees", sa.JSON(), nullable=True),
        sa.Column("status", postgresql.ENUM(name="meetingstatus", create_type=False), nullable=False),
        sa.Column("outcome_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_meeting_target_start", "investor_meetings", ["target_id", "starts_at"], unique=False)
    op.create_index("ix_investor_meetings_id", "investor_meetings", ["id"], unique=False)
    op.create_index("ix_investor_meetings_starts_at", "investor_meetings", ["starts_at"], unique=False)
    op.create_index("ix_investor_meetings_target_id", "investor_meetings", ["target_id"], unique=False)

    op.create_table(
        "diligence_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("item", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("provided_at", sa.DateTime(), nullable=True),
        sa.Column("artifact_uri", sa.String(length=1000), nullable=True),
        sa.Column("status", postgresql.ENUM(name="taskstatus", create_type=False), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_diligence_target_status", "diligence_requests", ["target_id", "status"], unique=False)
    op.create_index("ix_diligence_requests_id", "diligence_requests", ["id"], unique=False)
    op.create_index("ix_diligence_requests_status", "diligence_requests", ["status"], unique=False)
    op.create_index("ix_diligence_requests_target_id", "diligence_requests", ["target_id"], unique=False)

    op.create_table(
        "commitments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("investor_name", sa.String(length=300), nullable=False),
        sa.Column("amount", sa.Numeric(20, 2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", postgresql.ENUM(name="commitmentstatus", create_type=False), nullable=False),
        sa.Column("soft_circled_at", sa.DateTime(), nullable=True),
        sa.Column("signed_at", sa.DateTime(), nullable=True),
        sa.Column("wired_at", sa.DateTime(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_commitment_round_status", "commitments", ["round_id", "status"], unique=False)
    op.create_index("ix_commitments_id", "commitments", ["id"], unique=False)
    op.create_index("ix_commitments_round_id", "commitments", ["round_id"], unique=False)
    op.create_index("ix_commitments_status", "commitments", ["status"], unique=False)
    op.create_index("ix_commitments_target_id", "commitments", ["target_id"], unique=False)

    op.create_table(
        "fundraising_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignee", sa.String(length=200), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("status", postgresql.ENUM(name="taskstatus", create_type=False), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["round_id"], ["fundraising_rounds.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_task_status_due", "fundraising_tasks", ["status", "due_at"], unique=False)
    op.create_index("ix_fundraising_tasks_id", "fundraising_tasks", ["id"], unique=False)
    op.create_index("ix_fundraising_tasks_round_id", "fundraising_tasks", ["round_id"], unique=False)
    op.create_index("ix_fundraising_tasks_status", "fundraising_tasks", ["status"], unique=False)
    op.create_index("ix_fundraising_tasks_target_id", "fundraising_tasks", ["target_id"], unique=False)

def downgrade() -> None:
    for name in _TABLES:
        op.drop_table(name)

    bind = op.get_bind()
    # investmentstage is shared with pre-existing tables, so it is left in place.
    for enum in _ENUMS:
        if enum.name != "investmentstage":
            enum.drop(bind, checkfirst=True)
