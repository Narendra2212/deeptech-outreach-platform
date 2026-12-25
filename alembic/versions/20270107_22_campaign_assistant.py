"""AI help for campaigns: the brief, companies found, and each person's own emails

Revision ID: 20270107_22
Revises: 20270106_21
"""

import sqlalchemy as sa
from alembic import op

revision = "20270107_22"
down_revision = "20270106_21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("brief", sa.JSON(), nullable=True))
    op.add_column("campaigns", sa.Column("work", sa.JSON(), nullable=True))
    op.add_column("campaign_recipients", sa.Column("own_text", sa.JSON(), nullable=True))
    op.add_column(
        "campaign_recipients", sa.Column("own_text_by", sa.String(length=320), nullable=True)
    )
    op.add_column("campaign_recipients", sa.Column("own_text_problem", sa.Text(), nullable=True))
    op.create_table(
        "campaign_prospects",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("campaign_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("lead_id", sa.Integer(), nullable=True),
        sa.Column("firm_id", sa.Integer(), nullable=True),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("addresses", sa.JSON(), nullable=False),
        sa.Column("doubt", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("(account_id IS NULL) <> (firm_id IS NULL)", name="ck_prospect_one"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["sales_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lead_id"], ["sales_leads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["firm_id"], ["investor_firms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["investor_targets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "account_id", name="uq_prospect_account"),
        sa.UniqueConstraint("campaign_id", "firm_id", name="uq_prospect_firm"),
    )
    for column in ("campaign_id", "account_id", "firm_id"):
        op.create_index(
            f"ix_campaign_prospects_{column}", "campaign_prospects", [column], unique=False
        )


def downgrade() -> None:
    op.drop_table("campaign_prospects")
    for column in ("own_text_problem", "own_text_by", "own_text"):
        op.drop_column("campaign_recipients", column)
    for column in ("work", "brief"):
        op.drop_column("campaigns", column)
