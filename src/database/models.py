"""SQLAlchemy database models."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy import (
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
    ApplicationStatus,
    EmailStatus,
    FinancialAuditAction,
    FinancialBasis,
    InvestmentStage,
    OpportunityType,
    Priority,
    ReviewStatus,
    StakeholderType,
    TRLLevel,
)
from src.database.connection import Base


class TimestampMixin:
    """Mixin for timestamp columns."""

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class Opportunity(Base, TimestampMixin):
    """Base model for all funding opportunities."""

    __tablename__ = "opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(500), unique=True, index=True)

    opportunity_type: Mapped[OpportunityType] = mapped_column(
        SQLEnum(OpportunityType), nullable=False, index=True
    )
    sectors: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)

    country: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location: Mapped[str | None] = mapped_column(String(500), nullable=True)

    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    application_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligibility: Mapped[str | None] = mapped_column(Text, nullable=True)
    requirements: Mapped[str | None] = mapped_column(Text, nullable=True)

    funding_amount: Mapped[str | None] = mapped_column(String(200), nullable=True)
    funding_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    funding_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    funding_currency: Mapped[str] = mapped_column(String(10), default="USD")

    equity_percentage: Mapped[float | None] = mapped_column(Float, nullable=True)
    investment_stage: Mapped[InvestmentStage | None] = mapped_column(
        SQLEnum(InvestmentStage), nullable=True
    )
    trl_level: Mapped[TRLLevel | None] = mapped_column(SQLEnum(TRLLevel), nullable=True)

    program_duration: Mapped[str | None] = mapped_column(String(200), nullable=True)

    application_opens: Mapped[Date | None] = mapped_column(Date, nullable=True)
    application_closes: Mapped[Date | None] = mapped_column(Date, nullable=True)
    is_rolling: Mapped[bool] = mapped_column(Boolean, default=False)

    email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    twitter_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    contact_form_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    public_email: Mapped[str | None] = mapped_column(String(300), nullable=True)

    portfolio: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_data: Mapped[dict | None] = mapped_column(JSON, default=dict)

    # AI Ranking
    opportunity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority: Mapped[Priority] = mapped_column(SQLEnum(Priority), default=Priority.MEDIUM)

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    last_scraped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Relationships
    contacts: Mapped[list["Contact"]] = relationship(
        "Contact", back_populates="opportunity", cascade="all, delete-orphan"
    )
    applications: Mapped[list["Application"]] = relationship(
        "Application", back_populates="opportunity"
    )

    __table_args__ = (
        Index("idx_opportunity_type_country", "opportunity_type", "country"),
        Index("idx_opportunity_sectors", "sectors", postgresql_using="gin"),
        Index("idx_opportunity_score", "opportunity_score"),
    )


class Contact(Base, TimestampMixin):
    """Contact information for opportunities."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id"), nullable=True
    )
    startup_id: Mapped[int | None] = mapped_column(ForeignKey("startups.id"), nullable=True)
    investor_id: Mapped[int | None] = mapped_column(ForeignKey("investors.id"), nullable=True)

    name: Mapped[str] = mapped_column(String(300), nullable=False)
    role: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    email_status: Mapped[EmailStatus] = mapped_column(
        SQLEnum(EmailStatus), default=EmailStatus.UNVERIFIED
    )
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    twitter_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Relationships
    opportunity: Mapped[Optional["Opportunity"]] = relationship(
        "Opportunity", back_populates="contacts"
    )
    startup: Mapped[Optional["Startup"]] = relationship("Startup", back_populates="contacts")
    investor: Mapped[Optional["Investor"]] = relationship("Investor", back_populates="contacts")

    __table_args__ = (
        UniqueConstraint("opportunity_id", "email", name="uq_contact_opportunity_email"),
    )


class Investor(Base, TimestampMixin):
    """Investor/Venture Capital firm model."""

    __tablename__ = "investors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(500), unique=True, index=True)

    investor_type: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )  # vc, angel, corporate, family_office, government

    sectors: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    investment_thesis: Mapped[str | None] = mapped_column(Text, nullable=True)

    country: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)

    website: Mapped[str | None] = mapped_column(String(500), nullable=True)

    ticket_size_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    ticket_size_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    ticket_currency: Mapped[str] = mapped_column(String(10), default="USD")

    investment_stages: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)

    aum: Mapped[str | None] = mapped_column(String(200), nullable=True)

    email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    twitter_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    portfolio: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_data: Mapped[dict | None] = mapped_column(JSON, default=dict)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)

    # AI Ranking
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority: Mapped[Priority] = mapped_column(SQLEnum(Priority), default=Priority.MEDIUM)

    # Relationships
    contacts: Mapped[list["Contact"]] = relationship(
        "Contact", back_populates="investor", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_investor_type_country", "investor_type", "country"),
        Index("idx_investor_sectors", "sectors", postgresql_using="gin"),
    )


class Startup(Base, TimestampMixin):
    """Startup database model."""

    __tablename__ = "startups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(500), unique=True, index=True)

    sectors: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    technology: Mapped[str | None] = mapped_column(Text, nullable=True)

    country: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)

    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    funding_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    funding_currency: Mapped[str] = mapped_column(String(10), default="USD")
    funding_stage: Mapped[InvestmentStage | None] = mapped_column(
        SQLEnum(InvestmentStage), nullable=True
    )

    founded_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    employees: Mapped[str | None] = mapped_column(String(50), nullable=True)

    founders: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)
    investors: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)

    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_data: Mapped[dict | None] = mapped_column(JSON, default=dict)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Relationships
    contacts: Mapped[list["Contact"]] = relationship(
        "Contact", back_populates="startup", cascade="all, delete-orphan"
    )


class Application(Base, TimestampMixin):
    """CRM Application tracking model."""

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id"), nullable=False)

    status: Mapped[ApplicationStatus] = mapped_column(
        SQLEnum(ApplicationStatus), default=ApplicationStatus.DISCOVERED
    )

    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    submitted_by: Mapped[str | None] = mapped_column(String(300), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    documents: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)

    reminder_date: Mapped[Date | None] = mapped_column(Date, nullable=True)
    follow_up_date: Mapped[Date | None] = mapped_column(Date, nullable=True)

    priority: Mapped[Priority] = mapped_column(SQLEnum(Priority), default=Priority.MEDIUM)

    # Relationships
    opportunity: Mapped["Opportunity"] = relationship("Opportunity", back_populates="applications")
    history: Mapped[list["ApplicationHistory"]] = relationship(
        "ApplicationHistory", back_populates="application", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_application_status", "status"),
        Index("idx_application_reminder", "reminder_date"),
    )


class ApplicationHistory(Base, TimestampMixin):
    """Application status history."""

    __tablename__ = "application_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), nullable=False)

    from_status: Mapped[ApplicationStatus | None] = mapped_column(
        SQLEnum(ApplicationStatus), nullable=True
    )
    to_status: Mapped[ApplicationStatus] = mapped_column(SQLEnum(ApplicationStatus), nullable=False)

    changed_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Relationships
    application: Mapped["Application"] = relationship("Application", back_populates="history")


class OutreachTemplate(Base, TimestampMixin):
    """Email/outreach template model."""

    __tablename__ = "outreach_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    template_type: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )  # grant_application, cold_email, investor_email, follow_up, linkedin

    subject_template: Mapped[str] = mapped_column(String(500), nullable=False)
    body_template: Mapped[str] = mapped_column(Text, nullable=False)

    sectors: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    opportunity_types: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)

    variables: Mapped[list[str] | None] = mapped_column(ARRAY(String), default=list)


class SentOutreach(Base, TimestampMixin):
    """Sent outreach tracking."""

    __tablename__ = "sent_outreach"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    template_id: Mapped[int | None] = mapped_column(
        ForeignKey("outreach_templates.id"), nullable=True
    )

    recipient_type: Mapped[str] = mapped_column(String(100), nullable=False)
    recipient_id: Mapped[int] = mapped_column(Integer, nullable=False)

    recipient_email: Mapped[str] = mapped_column(String(300), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)

    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    status: Mapped[str] = mapped_column(String(50), default="draft")

    __table_args__ = (Index("idx_sent_outreach_status", "status"),)


class ScrapingJob(Base, TimestampMixin):
    """Scraping job tracking."""

    __tablename__ = "scraping_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    job_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(500), nullable=False)

    status: Mapped[str] = mapped_column(
        String(50), default="pending", index=True
    )  # pending, running, completed, failed, retrying

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    items_found: Mapped[int] = mapped_column(Integer, default=0)
    items_processed: Mapped[int] = mapped_column(Integer, default=0)
    items_failed: Mapped[int] = mapped_column(Integer, default=0)

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    schedule: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )  # daily, weekly, monthly

    __table_args__ = (Index("idx_scraping_job_status_type", "status", "job_type"),)


class DuplicateRecord(Base, TimestampMixin):
    """Deduplication tracking."""

    __tablename__ = "duplicate_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    canonical_id: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_id: Mapped[int] = mapped_column(Integer, nullable=False)

    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    merge_fields: Mapped[dict | None] = mapped_column(JSON, default=dict)

    status: Mapped[str] = mapped_column(String(50), default="pending")  # pending, merged, rejected


# ---------------------------------------------------------------------------
# Financial records
#
# Everything below holds Aerora's own books, so the rules are stricter than for
# the externally-sourced opportunity data above:
#
#   * Monetary columns use Numeric, never Float. Binary floating point cannot
#     represent decimal currency exactly, and these figures reach investors.
#   * Every period records whether it is an actual, a forecast or an assumption.
#   * Every period carries a review status; only APPROVED may be used in an
#     external representation.
#   * Mutations are written to an append-only audit trail.
# ---------------------------------------------------------------------------

#: Monetary precision. 18 integer digits with 2 decimal places covers any
#: plausible company figure without losing cents.
MONEY = Numeric(20, 2)

#: Share counts are whole numbers but can exceed a 32-bit integer, and
#: fractional shares arise in modelled rounds, so store them as Numeric too.
SHARES = Numeric(24, 6)

#: Ratios such as discounts and pool targets, stored as fractions of one.
RATIO = Numeric(12, 8)


class FinancialPeriod(Base, TimestampMixin):
    """One month of company financials.

    Mirrors the month row consumed by :mod:`src.finance.metrics`, so a period
    can be handed to the calculation engine without reshaping. Revenue and cost
    components are stored separately rather than pre-totalled, because the
    engine derives revenue, costs, P&L and cumulative cash itself.

    Nullable component columns are meaningful: a month where every component is
    NULL carries no data and must not be reported as breaking even on zero cash.
    """

    __tablename__ = "financial_periods"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    #: Calendar month as ``YYYY-MM``. Unique per basis so an actual and a
    #: forecast for the same month can coexist.
    month: Mapped[str] = mapped_column(String(7), nullable=False, index=True)

    basis: Mapped[FinancialBasis] = mapped_column(
        SQLEnum(FinancialBasis), nullable=False, default=FinancialBasis.ACTUAL, index=True
    )
    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus), nullable=False, default=ReviewStatus.DRAFT, index=True
    )

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    # Revenue components
    saas: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    ads: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    fde: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    other_rev: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    # Cost components
    payroll: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    infra: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    other: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    #: Non-operating cash in for the month, such as a funding tranche landing.
    #: Excluded from P&L but included in the cash roll-forward.
    inflow: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    # Operating metrics
    headcount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    traffic: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    platforms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paying: Mapped[int | None] = mapped_column(Integer, nullable=True)
    invoices: Mapped[int | None] = mapped_column(Integer, nullable=True)
    users: Mapped[int | None] = mapped_column(Integer, nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    approved_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    evidence: Mapped[list["FinancialEvidence"]] = relationship(
        "FinancialEvidence", back_populates="period", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("month", "basis", name="uq_financial_period_month_basis"),
        Index("idx_financial_period_basis_status", "basis", "review_status"),
    )

    @property
    def is_approved(self) -> bool:
        """Whether this period may be used in an external representation."""
        return self.review_status == ReviewStatus.APPROVED

    def to_month_row(self) -> dict:
        """Render as the mapping expected by :func:`src.finance.metrics.derive`.

        Keys use the upstream camelCase names so the ported engine stays a
        faithful translation and needs no adapter of its own.
        """
        return {
            "month": self.month,
            "saas": self.saas,
            "ads": self.ads,
            "fde": self.fde,
            "otherRev": self.other_rev,
            "payroll": self.payroll,
            "infra": self.infra,
            "other": self.other,
            "inflow": self.inflow,
            "headcount": self.headcount,
            "traffic": self.traffic,
            "pages": self.pages,
            "platforms": self.platforms,
            "paying": self.paying,
            "invoices": self.invoices,
            "users": self.users,
        }


class FinancialEvidence(Base, TimestampMixin):
    """A source document backing a financial figure.

    Keeps the provenance of a number attached to the number. Page and extraction
    references are populated by the document pipeline so a figure in an investor
    update can be traced to the page it came from.
    """

    __tablename__ = "financial_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    period_id: Mapped[int] = mapped_column(
        ForeignKey("financial_periods.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: Which column on the period this evidence supports, e.g. ``payroll``.
    field_name: Mapped[str] = mapped_column(String(100), nullable=False)

    source_type: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # bank_statement, invoice, payroll_report, ledger_export, manual

    document_uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    document_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: 1-based page number within the source document, where applicable.
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Extractor metadata, including bounding boxes and table coordinates.
    extraction_metadata: Mapped[dict | None] = mapped_column(JSON, default=dict)

    #: The value as read from the source, before any adjustment.
    asserted_value: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    period: Mapped["FinancialPeriod"] = relationship(
        "FinancialPeriod", back_populates="evidence"
    )

    __table_args__ = (Index("idx_evidence_period_field", "period_id", "field_name"),)


class FinancialAuditEntry(Base):
    """Append-only audit trail for financial records.

    Deliberately has no ``updated_at`` and no update path: rows are inserted and
    never modified. Deleting or rewriting history would defeat the purpose, so
    the application only ever appends here.
    """

    __tablename__ = "financial_audit_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )

    entity_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    action: Mapped[FinancialAuditAction] = mapped_column(
        SQLEnum(FinancialAuditAction), nullable=False
    )

    #: Who made the change. An automated process records its own identifier.
    actor: Mapped[str] = mapped_column(String(200), nullable=False)

    #: Changed fields as ``{field: {"from": old, "to": new}}``. Values are
    #: JSON-encoded strings so Decimal precision survives the round trip.
    changes: Mapped[dict | None] = mapped_column(JSON, default=dict)

    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("idx_financial_audit_entity", "entity_type", "entity_id", "created_at"),
    )


class CapTableStakeholder(Base, TimestampMixin):
    """A holder of shares on the cap table.

    Consumed by :func:`src.finance.metrics.model_round` via
    :meth:`to_cap_entry`. The unallocated option pool is recorded as a
    stakeholder with ``stakeholder_type = POOL`` so the round model can separate
    it from issued stock.
    """

    __tablename__ = "cap_table_stakeholders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    stakeholder_type: Mapped[StakeholderType] = mapped_column(
        SQLEnum(StakeholderType), nullable=False, default=StakeholderType.COMMON
    )

    shares: Mapped[Decimal] = mapped_column(SHARES, nullable=False, default=0)

    #: Share class label as it appears on the certificate, e.g. "Series A Pref".
    share_class: Mapped[str | None] = mapped_column(String(100), nullable=True)

    issued_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus), nullable=False, default=ReviewStatus.DRAFT, index=True
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    __table_args__ = (
        Index("idx_stakeholder_type_active", "stakeholder_type", "is_active"),
    )

    def to_cap_entry(self) -> dict:
        """Render as a stakeholder entry for the round model.

        ``type`` is capitalised to ``"Pool"`` for pool rows because the ported
        engine matches that literal, preserving upstream behaviour.
        """
        return {
            "name": self.name,
            "type": "Pool" if self.stakeholder_type == StakeholderType.POOL else "Common",
            "shares": self.shares,
        }


class SafeInstrument(Base, TimestampMixin):
    """A SAFE awaiting conversion in a priced round.

    Principal, cap and discount feed the post-money SAFE percentage method in
    :func:`src.finance.metrics.model_round`. ``discount`` is a fraction of one,
    so a 20% discount is stored as ``0.20``.
    """

    __tablename__ = "safe_instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    investor_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    investor_id: Mapped[int | None] = mapped_column(
        ForeignKey("investors.id", ondelete="SET NULL"), nullable=True, index=True
    )

    principal: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    valuation_cap: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    discount: Mapped[Decimal | None] = mapped_column(RATIO, nullable=True)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    signed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: Set once the SAFE converts in a priced round; unconverted SAFEs are NULL.
    converted_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    is_post_money: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus), nullable=False, default=ReviewStatus.DRAFT, index=True
    )

    document_uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    investor: Mapped["Investor | None"] = relationship("Investor")

    __table_args__ = (Index("idx_safe_converted", "converted_on"),)

    @property
    def is_outstanding(self) -> bool:
        """Whether this SAFE still converts in the next priced round."""
        return self.converted_on is None

    def to_safe_entry(self) -> dict:
        """Render as a SAFE entry for the round model."""
        return {
            "investor": self.investor_name,
            "principal": self.principal,
            "cap": self.valuation_cap,
            "discount": self.discount,
        }


class AgentRun(Base):
    """A record of one skill executed by an agent.

    This is the structured platform record that replaces the upstream skills'
    file-based outputs. It exists for accountability as much as for retrieval:
    when an agent states a financial figure, this row shows which skill it ran,
    which figures it was given, and whether those figures had cleared review.

    Append-only in the same spirit as :class:`FinancialAuditEntry`: a run is
    what happened, so it is never rewritten. Review decisions are recorded by
    updating ``review_status`` only, and any such change is additionally logged
    to the financial audit trail.
    """

    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )

    agent_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    skill_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    skill_pack: Mapped[str] = mapped_column(String(100), nullable=False)

    #: Who or what initiated the run.
    actor: Mapped[str] = mapped_column(String(200), nullable=False)

    request: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str] = mapped_column(Text, nullable=False)

    #: Figures handed to the agent, as exact decimal strings. Stored verbatim so
    #: a disputed number can be traced to what the engine actually supplied.
    figures_used: Mapped[dict | None] = mapped_column(JSON, default=dict)

    #: Provenance of those figures.
    figures_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    figures_basis: Mapped[FinancialBasis | None] = mapped_column(
        SQLEnum(FinancialBasis), nullable=True
    )
    figures_approved: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    #: Output referencing company finances requires review before it may be
    #: used in an external representation.
    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus), nullable=False, default=ReviewStatus.DRAFT, index=True
    )

    warnings: Mapped[dict | None] = mapped_column(JSON, default=dict)

    __table_args__ = (
        Index("idx_agent_run_agent_skill", "agent_name", "skill_name", "created_at"),
        Index("idx_agent_run_review", "review_status", "created_at"),
    )

    @property
    def is_publishable(self) -> bool:
        """Whether this output may be used externally.

        Requires both that the run itself was reviewed and that the figures it
        quoted were approved actuals. An approved write-up of provisional
        numbers is still provisional.
        """
        return (
            self.review_status == ReviewStatus.APPROVED
            and self.figures_approved
            and self.figures_basis in (None, FinancialBasis.ACTUAL)
        )
