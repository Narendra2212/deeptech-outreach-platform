"""Financial periods, audit trail, cap table & SAFE instrument ORM models."""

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

    period: Mapped["FinancialPeriod"] = relationship("FinancialPeriod", back_populates="evidence")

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

    __table_args__ = (Index("idx_stakeholder_type_active", "stakeholder_type", "is_active"),)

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

