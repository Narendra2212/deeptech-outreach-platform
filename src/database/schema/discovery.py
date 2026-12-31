"""Discovery, scraping & legacy opportunity/application ORM models."""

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


from src.database.schema.mixins import TimestampMixin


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
