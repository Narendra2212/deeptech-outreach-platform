"""Programmes and where they were found, and applications from checklist to money spent."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum
from src.grants.rules import Finding, RuleKind

MONEY = Numeric(20, 2)


class GrantState(StrEnum):
    PREPARING = "preparing"
    PENDING_APPROVAL = "pending_approval"
    SUBMITTED = "submitted"
    CLARIFICATION = "clarification"
    AWARDED = "awarded"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    CLOSED = "closed"


class GrantApplication(Base, Stamped):
    __tablename__ = "grant_applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: The discovered programme, if it came from there.
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    programme: Mapped[str] = mapped_column(String(500), nullable=False)
    funder: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    #: When a person last checked the rules and date with the funder.
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    closes_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    state: Mapped[GrantState] = mapped_column(
        str_enum(GrantState), nullable=False, default=GrantState.PREPARING, index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    amount_requested: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    amount_awarded: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: The application text.
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The same text by section, when it is written that way. ``draft`` is made from it.
    sections: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    #: The last check of the text: what was found, and in which text.
    review: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    submitted_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: Where the acknowledgement, and later the agreement, is filed.
    acknowledgement: Mapped[str | None] = mapped_column(Text, nullable=True)
    agreement: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The ERPNext project the money is spent through.
    project: Mapped[str | None] = mapped_column(String(140), nullable=True)
    outcome_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    checklist: Mapped[list["GrantRequirement"]] = relationship(
        lazy="selectin", order_by="GrantRequirement.id"
    )
    budget: Mapped[list["GrantBudgetLine"]] = relationship(
        lazy="selectin", order_by="GrantBudgetLine.id"
    )
    milestones: Mapped[list["GrantMilestone"]] = relationship(
        lazy="selectin", order_by="GrantMilestone.due_on"
    )
    expenses: Mapped[list["GrantExpense"]] = relationship(
        lazy="selectin", order_by="GrantExpense.spent_on"
    )

    __mapper_args__ = {"version_id_col": version}


class GrantRequirement(Base):
    __tablename__ = "grant_requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("grant_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: How the company meets it, and where that is filed.
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    met_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    met_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GrantBudgetLine(Base):
    __tablename__ = "grant_budget_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("grant_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(200), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    __table_args__ = (
        UniqueConstraint("application_id", "category", name="uq_grant_budget_category"),
        CheckConstraint("amount > 0", name="ck_grant_budget_amount"),
    )


class GrantMilestone(Base):
    """A deliverable, and the instalment it releases."""

    __tablename__ = "grant_milestones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("grant_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    completion_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    received_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    bank_reference: Mapped[str | None] = mapped_column(String(300), nullable=True)


class GrantExpense(Base):
    """Spending charged to the grant. The accounting entry itself is in ERPNext."""

    __tablename__ = "grant_expenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("grant_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    budget_line_id: Mapped[int] = mapped_column(
        ForeignKey("grant_budget_lines.id"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False)
    #: The purchase invoice or payment. One document is charged once.
    document: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (CheckConstraint("amount > 0", name="ck_grant_expense_amount"),)


class FundingKind(StrEnum):
    GRANT = "grant"
    EQUITY = "equity"
    DEBT = "debt"
    REIMBURSEMENT = "reimbursement"
    SUBSIDY = "subsidy"
    PRIZE = "prize"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class ProgrammeStatus(StrEnum):
    OPEN = "open"
    FORTHCOMING = "forthcoming"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class SourceKind(StrEnum):
    #: A page whose links lead to programmes.
    SITE = "site"
    #: An RSS or Atom feed the funder publishes.
    FEED = "feed"


class GrantDetail(Base, Stamped):
    """What is known about a programme beyond the shared opportunity record."""

    __tablename__ = "grant_details"

    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), primary_key=True
    )
    funder: Mapped[str | None] = mapped_column(String(300), nullable=True)
    jurisdiction: Mapped[str | None] = mapped_column(String(200), nullable=True)
    funding_kind: Mapped[FundingKind] = mapped_column(
        str_enum(FundingKind), nullable=False, default=FundingKind.UNKNOWN
    )
    status: Mapped[ProgrammeStatus] = mapped_column(
        str_enum(ProgrammeStatus), nullable=False, default=ProgrammeStatus.UNKNOWN
    )
    amount_min: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    amount_max: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: What the applicant must put in, in the funder's words.
    matching: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligible_expenses: Mapped[str | None] = mapped_column(Text, nullable=True)
    excluded_expenses: Mapped[str | None] = mapped_column(Text, nullable=True)
    apply_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    guidelines_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    required_documents: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What an application must contain and is judged by, in the funder's words:
    #: ``{"sections": [{title, asks, words, characters, quote}], "criteria": [{quote, weight}]}``.
    asks: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    #: How well it suits us, by AI, with both sides quoted. Never whether we may apply.
    fit: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    #: What on the pages is unclear or contradicts itself.
    doubts: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    #: When a person last compared this record with the funder's page.
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)


class GrantRule(Base, Stamped):
    """One condition on who may apply."""

    __tablename__ = "grant_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[RuleKind] = mapped_column(str_enum(RuleKind), nullable=False)
    value: Mapped[Any] = mapped_column(JSON(none_as_null=True), nullable=True)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    confirmed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: For a condition only a person can judge.
    ruling: Mapped[Finding | None] = mapped_column(str_enum(Finding), nullable=True)
    ruling_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    ruled_by: Mapped[str | None] = mapped_column(String(320), nullable=True)


class GrantSource(Base, Stamped):
    """Where programmes are looked for."""

    __tablename__ = "grant_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False, unique=True)
    kind: Mapped[SourceKind] = mapped_column(str_enum(SourceKind), nullable=False)
    country: Mapped[str] = mapped_column(String(100), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: What happened, in words, so a source that stopped working is seen.
    last_result: Mapped[str | None] = mapped_column(Text, nullable=True)
