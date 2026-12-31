"""Email campaigns.

A campaign writes every message for every person before anyone approves it.
What is approved is therefore the exact text each person will get, and the
messages use the same approval, suppression list and send ledger as any other.
"""

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum


class Audience(StrEnum):
    CUSTOMERS = "customers"
    INVESTORS = "investors"


#: Whose permissions and sending mode govern each audience.
AREA_OF = {Audience.CUSTOMERS: "sales", Audience.INVESTORS: "fundraising"}


class SendingMode(StrEnum):
    DRAFT_ONLY = "draft_only"
    APPROVAL = "approval"
    CONTROLLED = "controlled"


class CampaignState(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    ACTIVE = "active"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class RecipientState(StrEnum):
    READY = "ready"
    ACTIVE = "active"
    REPLIED = "replied"
    #: Every message went out and nobody answered.
    FINISHED = "finished"
    STOPPED = "stopped"


class Campaign(Base, Stamped):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    audience: Mapped[Audience] = mapped_column(str_enum(Audience), nullable=False, index=True)
    round_id: Mapped[int | None] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    state: Mapped[CampaignState] = mapped_column(
        str_enum(CampaignState), nullable=False, default=CampaignState.DRAFT, index=True
    )
    #: Signs the messages.
    sender_name: Mapped[str] = mapped_column(String(200), nullable=False)
    daily_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    #: Move people who never answered to "nurture" once the last message is out.
    then_nurture: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    #: Adds people by itself while they meet these conditions. Works only in
    #: controlled mode; see :mod:`src.outreach.policy`.
    auto_enrol: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    enrol_stages: Mapped[list | None] = mapped_column(JSON, nullable=True)
    enrol_kinds: Mapped[list | None] = mapped_column(JSON, nullable=True)
    enrol_min_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enrol_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enrol_until: Mapped[date | None] = mapped_column(Date, nullable=True)

    #: Who to look for and what to ask, when AI finds the people and writes the emails.
    brief: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: How far the background work has come; see :mod:`src.outreach.assistant`.
    work: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    steps: Mapped[list["CampaignStep"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="CampaignStep.position"
    )

    __table_args__ = (CheckConstraint("daily_limit BETWEEN 1 AND 50", name="ck_campaign_limit"),)


class CampaignStep(Base):
    __tablename__ = "campaign_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Days after the previous message. Ignored for the first.
    wait_days: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    #: Empty for a follow-up means a reply in the same conversation.
    subject: Mapped[str | None] = mapped_column(String(400), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)


class CampaignRecipient(Base, Stamped):
    __tablename__ = "campaign_recipients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_contacts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=True, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_people.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    state: Mapped[RecipientState] = mapped_column(
        str_enum(RecipientState), nullable=False, default=RecipientState.READY, index=True
    )
    stopped_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: A sentence written for this person, used where the text says {{note}}.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: "ai" when a model suggested it, so the approver can look harder.
    note_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    #: This person's own subjects and texts, in the order of the steps. Empty: the campaign's.
    own_text: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: "ai", or whoever edited it last.
    own_text_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    #: Why what the model wrote could not be used.
    own_text_problem: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Added by the campaign itself, under its standing approval.
    is_automatic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    __table_args__ = (
        UniqueConstraint("campaign_id", "contact_id", name="uq_campaign_contact"),
        UniqueConstraint("campaign_id", "person_id", name="uq_campaign_person"),
        CheckConstraint("(contact_id IS NULL) <> (person_id IS NULL)", name="ck_recipient_one"),
    )


class CampaignProspect(Base, Stamped):
    """An organisation being looked at for a campaign, and what its own website says."""

    __tablename__ = "campaign_prospects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=True, index=True
    )
    firm_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_firms.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    #: Word for word from their pages: ``[{"quote", "url"}]``. Nothing the model said itself.
    facts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: Published at their own domain: ``[{"address", "page_url", "context", "shared"}]``.
    addresses: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: Why it may not suit, or why it could not be read.
    doubt: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("campaign_id", "account_id", name="uq_prospect_account"),
        UniqueConstraint("campaign_id", "firm_id", name="uq_prospect_firm"),
        CheckConstraint("(account_id IS NULL) <> (firm_id IS NULL)", name="ck_prospect_one"),
    )


class SendingPolicy(Base):
    """What each side may do without a person approving. No row means approval."""

    __tablename__ = "sending_policies"

    area: Mapped[str] = mapped_column(String(20), primary_key=True)
    mode: Mapped[SendingMode] = mapped_column(str_enum(SendingMode), nullable=False)
    new_people_a_day: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(320), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
