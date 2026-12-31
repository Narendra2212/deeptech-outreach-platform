"""Add 10 high-traffic foreign-key indexes across outreach, CRM, and grants

Revision ID: 20270111_26
Revises: 20270110_25
"""

from alembic import op

revision = "20270111_26"
down_revision = "20270110_25"
branch_labels = None
depends_on = None

_FK_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_send_ledger_approval_id", "send_ledger", "approval_id"),
    ("ix_send_ledger_recipient_person_id", "send_ledger", "recipient_person_id"),
    ("ix_outreach_messages_round_id", "outreach_messages", "round_id"),
    ("ix_campaigns_round_id", "campaigns", "round_id"),
    ("ix_campaign_recipients_lead_id", "campaign_recipients", "lead_id"),
    ("ix_campaign_recipients_target_id", "campaign_recipients", "target_id"),
    ("ix_campaign_prospects_lead_id", "campaign_prospects", "lead_id"),
    ("ix_campaign_prospects_target_id", "campaign_prospects", "target_id"),
    ("ix_sales_activities_contact_id", "sales_activities", "contact_id"),
    ("ix_grant_expenses_budget_line_id", "grant_expenses", "budget_line_id"),
)


def upgrade() -> None:
    for index_name, table_name, column_name in _FK_INDEXES:
        op.create_index(
            index_name,
            table_name,
            [column_name],
            unique=False,
            if_not_exists=True,
        )


def downgrade() -> None:
    for index_name, table_name, _column_name in reversed(_FK_INDEXES):
        op.drop_index(
            index_name,
            table_name=table_name,
            if_exists=True,
        )
