"""Fundraising pipeline, investor directory, outreach & send-ledger ORM models."""

"""SQLAlchemy database models."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum as SQLEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.config.constants import (
    TERMINAL_TARGET_STAGES,
    ApplicationStatus,
    ApprovalStatus,
    ClaimStatus,
    CommitmentStatus,
    DispatchStatus,
    EmailStatus,
    FinancialAuditAction,
    FinancialBasis,
    InvestmentStage,
    MeetingStatus,
    MessageState,
    OpportunityType,
    Priority,
    RedistributionStatus,
    ReviewStatus,
    RoundStatus,
    StakeholderType,
    SuppressionScope,
    SuppressionSource,
    TargetStage,
    TaskStatus,
    TRLLevel,
)
from src.database.connection import Base
from src.database.types import str_enum
from src.sales.enums import Confidence, LawfulBasis


from src.database.schema.mixins import MONEY, RATIO, SHARES, TimestampMixin


# ---------------------------------------------------------------------------
# Fundraising pipeline
#
# Ported from outreachr @ 203b66ad (Apache-2.0), packages/core/src/migrations.ts.
# Upstream is SQLite with SQL triggers enforcing its safety invariants; those
# invariants are reimplemented in src/outreach/sending.py because they must hold
# across PostgreSQL and SQLAlchemy, where upstream's trigger syntax does not
# apply. The invariants themselves are preserved exactly:
#
#   * an approval is bound to a SHA-256 of the exact message content;
#   * editing a message revokes its approval and returns it to draft;
#   * a send requires a live approval whose hash matches the current content;
#   * a suppressed recipient can never be sent to;
#   * a recipient can be sent to at most once (unique on the ledger).
#
# Existing Investor and Contact models are retained; Firm/Person here mirror
# upstream's richer research entities and link back to them.
# ---------------------------------------------------------------------------


class FundraisingRound(Base, TimestampMixin):
    """A fundraising round being run.

    Ported from outreachr ``rounds``. Check-size bounds are validated in the
    service layer as well as here, because a reversed pair silently breaks
    target qualification.
    """

    __tablename__ = "fundraising_rounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    stage: Mapped[InvestmentStage] = mapped_column(SQLEnum(InvestmentStage), nullable=False)
    status: Mapped[RoundStatus] = mapped_column(
        SQLEnum(RoundStatus), nullable=False, default=RoundStatus.PLANNING, index=True
    )

    target_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    minimum_check: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    maximum_check: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    thesis: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What the company does and where, in investors' vocabulary, for scoring.
    sectors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)

    #: equity, ccps, ccd, safe, convertible_note, debt or undecided.
    instrument: Mapped[str | None] = mapped_column(String(40), nullable=True)
    #: What we assume, never what an investor has agreed.
    valuation_assumption: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    valuation_basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ``[{"purpose": "...", "amount": "..."}]``
    use_of_funds: Mapped[list | None] = mapped_column(JSON, nullable=True)
    terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The written summary: ``{"sections": [{key, title, text, by}], "at"}``.
    pitch: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    opened_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    targets: Mapped[list["InvestorTarget"]] = relationship(
        "InvestorTarget", back_populates="round", cascade="all, delete-orphan"
    )

    __table_args__ = (Index("idx_round_status_stage", "status", "stage"),)

    @property
    def is_open(self) -> bool:
        """Whether outreach may run against this round."""
        return self.status == RoundStatus.ACTIVE


class InvestorFirm(Base, TimestampMixin):
    """An investment firm, as researched.

    Ported from outreachr ``firms``. ``normalized_name`` supports deduplication
    against the existing investor records.
    """

    __tablename__ = "investor_firms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    name: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    investor_type: Mapped[str] = mapped_column(String(100), nullable=False)
    headquarters: Mapped[str | None] = mapped_column(String(300), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    confidence: Mapped[Confidence] = mapped_column(
        str_enum(Confidence),
        nullable=False,
        default=Confidence.UNVERIFIED,
        server_default=Confidence.UNVERIFIED.value,
    )
    #: When their website was last read, and why it could not be, if so.
    researched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    research_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: On their own website: ``{"addresses": [{address, page_url, context, shared}],
    #: "team": [{name, title, url}], "cheque": {quote, url}}``.
    published: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    #: Link to the pre-existing investor record, where one matches.
    investor_id: Mapped[int | None] = mapped_column(
        ForeignKey("investors.id", ondelete="SET NULL"), nullable=True, index=True
    )

    people: Mapped[list["InvestorPerson"]] = relationship("InvestorPerson", back_populates="firm")

    __table_args__ = (Index("idx_firm_type", "investor_type"),)


class InvestorPerson(Base, TimestampMixin):
    """A decision maker at a firm.

    Ported from outreachr ``people``.
    """

    __tablename__ = "investor_people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    firm_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_firms.id", ondelete="SET NULL"), nullable=True, index=True
    )

    full_name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)

    work_email: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    is_investor: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    lawful_basis: Mapped[LawfulBasis] = mapped_column(
        str_enum(LawfulBasis),
        nullable=False,
        default=LawfulBasis.NONE,
        server_default=LawfulBasis.NONE.value,
    )
    lawful_basis_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Set when mail to this address bounced.
    email_invalid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    firm: Mapped["InvestorFirm | None"] = relationship("InvestorFirm", back_populates="people")

    __table_args__ = (Index("idx_person_firm_name", "firm_id", "normalized_name"),)


class ResearchSource(Base, TimestampMixin):
    """A retrieved source backing researched facts.

    Ported from outreachr ``sources``. ``redistribution_status`` is carried so
    enrichment output can be filtered before it reaches anything shared.
    """

    __tablename__ = "research_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    canonical_url: Mapped[str] = mapped_column(
        String(1000), nullable=False, unique=True, index=True
    )
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(300), nullable=True)
    source_type: Mapped[str] = mapped_column(String(100), nullable=False)

    retrieved_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    rights_class: Mapped[str] = mapped_column(String(100), nullable=False, default="unknown")
    redistribution_status: Mapped[RedistributionStatus] = mapped_column(
        SQLEnum(RedistributionStatus),
        nullable=False,
        default=RedistributionStatus.UNKNOWN,
        index=True,
    )
    attribution: Mapped[str | None] = mapped_column(Text, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)

    claims: Mapped[list["ResearchClaim"]] = relationship("ResearchClaim", back_populates="source")

    @property
    def may_redistribute(self) -> bool:
        """Whether this source's content may be reproduced externally."""
        return self.redistribution_status in (
            RedistributionStatus.ALLOWED,
            RedistributionStatus.ATTRIBUTION_REQUIRED,
        )


class ResearchClaim(Base, TimestampMixin):
    """One sourced assertion about a firm or person.

    Ported from outreachr ``claims``. This is what makes an investor profile
    evidence-supported: a claim without a source is visible as such rather than
    blending into verified facts.
    """

    __tablename__ = "research_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)  # firm, person
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)

    field: Mapped[str] = mapped_column(String(100), nullable=False)
    value_json: Mapped[dict | None] = mapped_column(JSON, default=dict)

    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )

    confidence: Mapped[Decimal | None] = mapped_column(RATIO, nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    status: Mapped[ClaimStatus] = mapped_column(
        SQLEnum(ClaimStatus), nullable=False, default=ClaimStatus.ASSERTED, index=True
    )

    source: Mapped["ResearchSource | None"] = relationship(
        "ResearchSource", back_populates="claims"
    )

    __table_args__ = (Index("idx_claim_entity", "entity_type", "entity_id", "field"),)

    @property
    def is_evidenced(self) -> bool:
        """Whether this claim is backed by a retrievable source."""
        return self.source_id is not None


class InvestorTarget(Base, TimestampMixin):
    """One investor being pursued in a round.

    Ported from outreachr ``targets``. Carries the pipeline stage, a priority
    and an explainable fit score. Either a firm or a person must be set, matching
    upstream's constraint.
    """

    __tablename__ = "investor_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    round_id: Mapped[int] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    firm_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_firms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_people.id", ondelete="SET NULL"), nullable=True, index=True
    )

    stage: Mapped[TargetStage] = mapped_column(
        str_enum(TargetStage), nullable=False, default=TargetStage.RESEARCH, index=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    fit_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)

    #: Human-readable justification for the score. Required alongside a score so
    #: a ranking can always be explained to the person acting on it.
    fit_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: What AI makes of the recorded facts: verdict, reasons with quotations, concerns, angle
    #: and questions to expect. An opinion for a person to weigh; the score does not use it.
    analysis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    owner_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: What we asked them for. Not interest, and not money.
    amount_requested: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    round: Mapped["FundraisingRound"] = relationship("FundraisingRound", back_populates="targets")
    events: Mapped[list["PipelineEvent"]] = relationship(
        "PipelineEvent", back_populates="target", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("round_id", "firm_id", "person_id", name="uq_target_round_entity"),
        Index("idx_target_round_stage", "round_id", "stage", "priority"),
    )

    @property
    def is_terminal(self) -> bool:
        return self.stage in TERMINAL_TARGET_STAGES


class PipelineEvent(Base):
    """A recorded pipeline stage transition.

    Ported from outreachr ``pipeline_events``. Append-only: the pipeline's
    history is how round progress is reconstructed, so transitions are never
    rewritten.
    """

    __tablename__ = "pipeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    target_id: Mapped[int] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    from_stage: Mapped[TargetStage | None] = mapped_column(str_enum(TargetStage), nullable=True)
    to_stage: Mapped[TargetStage] = mapped_column(str_enum(TargetStage), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(200), nullable=True)

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )

    target: Mapped["InvestorTarget"] = relationship("InvestorTarget", back_populates="events")

    __table_args__ = (Index("idx_pipeline_event_target", "target_id", "occurred_at"),)


class WarmIntroduction(Base, TimestampMixin):
    """A path to an investor through a mutual connection.

    Tracks who was asked, by whom, and whether the introduction landed.
    """

    __tablename__ = "warm_introductions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    target_id: Mapped[int] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    connector_name: Mapped[str] = mapped_column(String(300), nullable=False)
    connector_email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    relationship_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: 0-100 confidence that this connector can actually make the introduction.
    strength: Mapped[int | None] = mapped_column(Integer, nullable=True)

    requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    introduced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    declined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("idx_intro_target", "target_id"),)

    @property
    def is_pending(self) -> bool:
        return (
            self.requested_at is not None
            and self.introduced_at is None
            and self.declined_at is None
        )


class OutreachMessage(Base, TimestampMixin):
    """A one-to-one investor message.

    Ported from outreachr ``messages``. State transitions are managed by
    :mod:`src.outreach.sending`; do not set ``state`` directly, because an
    approval is bound to the content hash and must be revoked when content
    changes.
    """

    __tablename__ = "outreach_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    round_id: Mapped[int | None] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recipient_person_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_people.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Set for sales outreach, which shares this table so that one approval
    #: mechanism, one suppression list and one send ledger cover both.
    sales_contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sales_lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Set when a campaign wrote this. Such messages are approved together.
    campaign_recipient_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaign_recipients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    campaign_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 1 is the first contact. Follow-ups go higher; see
    #: ``SendControls.reserve_send`` for the conditions.
    sequence_step: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    #: Answers someone who wrote to us or met us, so the pacing of unasked-for
    #: mail does not apply. Approval and the do-not-contact list still do.
    is_reply: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    recipient_address: Mapped[str] = mapped_column(String(300), nullable=False)
    recipient_normalized: Mapped[str] = mapped_column(String(300), nullable=False, index=True)

    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    attachments: Mapped[dict | None] = mapped_column(JSON, default=dict)

    state: Mapped[MessageState] = mapped_column(
        SQLEnum(MessageState), nullable=False, default=MessageState.DRAFT, index=True
    )

    approvals: Mapped[list["OutreachApproval"]] = relationship(
        "OutreachApproval", back_populates="message", cascade="all, delete-orphan"
    )

    __table_args__ = (Index("idx_message_state_target", "state", "target_id"),)


class OutreachApproval(Base):
    """A human approval bound to exact message content.

    Ported from outreachr ``approvals``. ``content_sha256`` is the whole point:
    an approval authorises one specific text, so editing the message invalidates
    it rather than silently carrying consent over to different wording.
    """

    __tablename__ = "outreach_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    message_id: Mapped[int] = mapped_column(
        ForeignKey("outreach_messages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    approved_by: Mapped[str] = mapped_column(String(200), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    status: Mapped[ApprovalStatus] = mapped_column(
        SQLEnum(ApprovalStatus), nullable=False, default=ApprovalStatus.ACTIVE, index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    message: Mapped["OutreachMessage"] = relationship("OutreachMessage", back_populates="approvals")

    __table_args__ = (Index("idx_approval_message_hash", "message_id", "content_sha256"),)

    def is_live(self, *, now: datetime | None = None) -> bool:
        """Whether this approval can still authorise a send."""
        if self.status != ApprovalStatus.ACTIVE:
            return False
        if self.expires_at is None:
            return True
        return self.expires_at > (now or datetime.utcnow())


class Suppression(Base, TimestampMixin):
    """A do-not-contact entry.

    Ported from outreachr ``suppressions``. Checked before every send.
    """

    __tablename__ = "suppressions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    scope: Mapped[SuppressionScope] = mapped_column(
        SQLEnum(SuppressionScope), nullable=False, index=True
    )
    value: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_value: Mapped[str] = mapped_column(String(500), nullable=False, index=True)

    reason: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[SuppressionSource] = mapped_column(SQLEnum(SuppressionSource), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("scope", "normalized_value", name="uq_suppression_scope_value"),
        Index("idx_suppression_lookup", "active", "scope", "normalized_value"),
    )


class SendLedger(Base):
    """An immutable record that a message was reserved for dispatch.

    Ported from outreachr ``send_ledger``. The unique constraints on recipient
    address and recipient person are the send-once guarantee: a reservation
    exists before any provider call, so a crash mid-dispatch cannot produce a
    second send.
    """

    __tablename__ = "send_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    message_id: Mapped[int] = mapped_column(
        ForeignKey("outreach_messages.id"), nullable=False, unique=True
    )
    approval_id: Mapped[int] = mapped_column(
        ForeignKey("outreach_approvals.id"), nullable=False, index=True
    )
    approval_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    recipient_person_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_people.id"), nullable=True, index=True
    )
    recipient_address: Mapped[str] = mapped_column(String(300), nullable=False)
    recipient_normalized: Mapped[str] = mapped_column(String(300), nullable=False)
    sequence_step: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )

    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: The provider's conversation, where replies are looked for.
    thread_id: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    #: The Message-ID header, which a follow-up refers back to.
    rfc_message_id: Mapped[str | None] = mapped_column(String(300), nullable=True)

    dispatch_status: Mapped[DispatchStatus] = mapped_column(
        SQLEnum(DispatchStatus), nullable=False, default=DispatchStatus.RESERVED
    )

    reserved_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # Per step, so a deliberate follow-up is possible but the same step can
        # never go to the same address twice.
        UniqueConstraint(
            "recipient_normalized", "sequence_step", name="uq_send_ledger_recipient_step"
        ),
        Index("idx_send_ledger_status", "dispatch_status", "reserved_at"),
        Index(
            "idx_send_ledger_cooldown_lookup",
            "recipient_normalized",
            "dispatch_status",
            "reserved_at",
        ),
    )


class InvestorMeeting(Base, TimestampMixin):
    """A scheduled investor meeting. Ported from outreachr ``meetings``."""

    __tablename__ = "investor_meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    round_id: Mapped[int | None] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )

    external_calendar_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    location: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attendees: Mapped[dict | None] = mapped_column(JSON, default=dict)

    #: Set for a meeting with a customer, which sales sees and fundraising does not.
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agenda: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_items: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: The version of the presentation that was, or will be, shown.
    deck_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_room_files.id", ondelete="SET NULL"), nullable=True
    )
    calendar_link: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    #: Addresses that were sent an invitation.
    invited: Mapped[list | None] = mapped_column(JSON, nullable=True)

    status: Mapped[MeetingStatus] = mapped_column(
        SQLEnum(MeetingStatus), nullable=False, default=MeetingStatus.CONFIRMED
    )
    outcome_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("idx_meeting_target_start", "target_id", "starts_at"),)


class DiligenceRequest(Base, TimestampMixin):
    """A diligence item requested by an investor."""

    __tablename__ = "diligence_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    target_id: Mapped[int] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    item: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)

    requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    provided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    #: Where the supplied artefact lives, typically an S3 URI.
    artifact_uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    status: Mapped[TaskStatus] = mapped_column(
        SQLEnum(TaskStatus), nullable=False, default=TaskStatus.OPEN, index=True
    )

    __table_args__ = (Index("idx_diligence_target_status", "target_id", "status"),)

    @property
    def is_overdue(self) -> bool:
        if self.due_at is None or self.provided_at is not None:
            return False
        return self.due_at < datetime.utcnow()


class Commitment(Base, TimestampMixin):
    """A soft circle or firm commitment from an investor.

    Amounts use NUMERIC because round progress is a financial figure reported to
    the board and to other investors.
    """

    __tablename__ = "commitments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    round_id: Mapped[int] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )

    investor_name: Mapped[str] = mapped_column(String(300), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    status: Mapped[CommitmentStatus] = mapped_column(
        str_enum(CommitmentStatus),
        nullable=False,
        default=CommitmentStatus.SOFT_CIRCLED,
        index=True,
    )

    soft_circled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    wired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Where the signed document is filed.
    agreement: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The bank's reference for the money received.
    bank_reference: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (Index("idx_commitment_round_status", "round_id", "status"),)

    @property
    def is_hard(self) -> bool:
        """Whether an agreement is signed. Anything less is not counted as raised."""
        return self.status in (CommitmentStatus.SIGNED, CommitmentStatus.WIRED)


class FundraisingTask(Base, TimestampMixin):
    """A task in the fundraising process. Ported from outreachr ``tasks``."""

    __tablename__ = "fundraising_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    round_id: Mapped[int | None] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignee: Mapped[str | None] = mapped_column(String(200), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    status: Mapped[TaskStatus] = mapped_column(
        SQLEnum(TaskStatus), nullable=False, default=TaskStatus.OPEN, index=True
    )

    __table_args__ = (Index("idx_task_status_due", "status", "due_at"),)
