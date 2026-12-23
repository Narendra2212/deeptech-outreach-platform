"""Grant applications, from checklist to money spent."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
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
    budget_line_id: Mapped[int] = mapped_column(ForeignKey("grant_budget_lines.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False)
    #: The purchase invoice or payment. One document is charged once.
    document: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (CheckConstraint("amount > 0", name="ck_grant_expense_amount"),)
