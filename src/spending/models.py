"""Tables for spending.

These are management figures: what was planned, agreed, billed and paid. The
official accounts stay with the accountant or in ERPNext. Nothing here pays
anyone, and no bank details are kept.
"""

from __future__ import annotations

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
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow
from src.projects.models import Milestone, Project

MONEY = Numeric(20, 2)
QUANTITY = Numeric(14, 3)


class BudgetState(StrEnum):
    #: Written, and not yet agreed. Nothing may be spent against it.
    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"


class PurchaseState(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    #: A person placed the order. The money is committed.
    ORDERED = "ordered"
    RECEIVED = "received"
    #: Nothing more will be billed.
    CLOSED = "closed"
    CANCELLED = "cancelled"


class BillState(StrEnum):
    RECORDED = "recorded"
    #: May be paid: it matches an approved purchase, or was approved itself.
    APPROVED = "approved"
    PAID = "paid"
    #: Entered by mistake. Counts for nothing.
    VOID = "void"


class Budget(Base, Stamped):
    """Money set aside for one project, or for running the company.

    A grant's budget is not copied here: it stays on the grant application,
    where the funder's own categories are.
    """

    __tablename__ = "spending_budgets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("prototype_projects.id"), nullable=True, index=True
    )
    state: Mapped[BudgetState] = mapped_column(
        str_enum(BudgetState), nullable=False, default=BudgetState.DRAFT, index=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Salaries and the like. Only people who may see the finances see it.
    confidential: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Amounts waiting to be agreed, as [category, amount]. ``lines`` holds only
    #: amounts that were agreed.
    proposal: Mapped[list[Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    proposal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    lines: Mapped[list[BudgetLine]] = relationship(
        back_populates="budget", lazy="selectin", order_by="BudgetLine.id"
    )
    project: Mapped[Project | None] = relationship(lazy="joined")

    __mapper_args__ = {"version_id_col": version}


class BudgetLine(Base):
    __tablename__ = "spending_budget_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    budget_id: Mapped[int] = mapped_column(
        ForeignKey("spending_budgets.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(200), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    budget: Mapped[Budget] = relationship(back_populates="lines", lazy="joined")

    __table_args__ = (
        UniqueConstraint("budget_id", "category", name="uq_spending_budget_category"),
        CheckConstraint("amount >= 0", name="ck_spending_budget_amount"),
    )


class _Charged:
    """What a purchase or bill is spent on."""

    budget_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("spending_budget_lines.id"), nullable=True, index=True
    )
    grant_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("grant_budget_lines.id"), nullable=True, index=True
    )
    milestone_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_milestones.id"), nullable=True, index=True
    )


class Purchase(Base, Stamped, _Charged):
    __tablename__ = "purchases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    vendor: Mapped[str] = mapped_column(String(300), nullable=False)
    vendor_key: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    #: The quotes compared, and where they are.
    quotes: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[PurchaseState] = mapped_column(
        str_enum(PurchaseState), nullable=False, default=PurchaseState.DRAFT, index=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    #: Tax, delivery and duty on top of the lines.
    extra_charges: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    needed_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    requested_by: Mapped[str] = mapped_column(String(320), nullable=False)
    ordered_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ordered_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    order_reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    received_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    lines: Mapped[list[PurchaseLine]] = relationship(
        lazy="selectin", order_by="PurchaseLine.id", cascade="all, delete-orphan"
    )
    budget_line: Mapped[BudgetLine | None] = relationship(lazy="joined")
    milestone: Mapped[Milestone | None] = relationship(lazy="joined")

    __table_args__ = (CheckConstraint("total > 0", name="ck_purchase_total"),)
    __mapper_args__ = {"version_id_col": version}


class PurchaseLine(Base):
    __tablename__ = "purchase_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("purchases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)


class RecurringCost(Base, Stamped):
    """A cost expected every month, such as salaries or rent.

    An expectation, used to look ahead. What was really spent is a bill.
    """

    __tablename__ = "recurring_costs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (CheckConstraint("amount > 0", name="ck_recurring_amount"),)
    __mapper_args__ = {"version_id_col": version}


class Bill(Base, Stamped, _Charged):
    __tablename__ = "spending_bills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendor: Mapped[str] = mapped_column(String(300), nullable=False)
    vendor_key: Mapped[str] = mapped_column(String(300), nullable=False)
    number: Mapped[str] = mapped_column(String(100), nullable=False)
    billed_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    #: The whole bill, tax included.
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: How much of it is tax, as printed on the bill.
    tax: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[BillState] = mapped_column(
        str_enum(BillState), nullable=False, default=BillState.RECORDED, index=True
    )
    purchase_id: Mapped[int | None] = mapped_column(
        ForeignKey("purchases.id"), nullable=True, index=True
    )
    recurring_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurring_costs.id"), nullable=True, index=True
    )
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The entry on the grant, made once the bill is fully paid.
    grant_expense_id: Mapped[int | None] = mapped_column(
        ForeignKey("grant_expenses.id"), nullable=True, unique=True
    )
    #: Why it could not be charged to the grant.
    grant_problem: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    files: Mapped[list[BillFile]] = relationship(lazy="selectin", order_by="BillFile.id")
    payments: Mapped[list[BillPayment]] = relationship(
        lazy="selectin", order_by="(BillPayment.paid_on, BillPayment.id)"
    )
    purchase: Mapped[Purchase | None] = relationship(lazy="joined")
    recurring: Mapped[RecurringCost | None] = relationship(lazy="joined")
    budget_line: Mapped[BudgetLine | None] = relationship(lazy="joined")
    milestone: Mapped[Milestone | None] = relationship(lazy="joined")

    __table_args__ = (
        # The same bill entered twice would be paid twice.
        Index(
            "uq_bill_vendor_number",
            "vendor_key",
            "number",
            unique=True,
            postgresql_where=text("state <> 'void'"),
        ),
        CheckConstraint("amount > 0", name="ck_bill_amount"),
        CheckConstraint("tax >= 0 AND tax <= amount", name="ck_bill_tax"),
    )
    __mapper_args__ = {"version_id_col": version}


class BillFile(Base):
    """The bill itself, a receipt, or the bank's advice of a payment."""

    __tablename__ = "spending_bill_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("spending_bills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class BillPayment(Base):
    """A payment a person made at the bank and recorded here afterwards."""

    __tablename__ = "spending_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("spending_bills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    #: Who received it, when that is not the vendor: the tax office, or a
    #: person who paid the vendor themselves.
    paid_to: Mapped[str | None] = mapped_column(String(300), nullable=True)
    bank_reference: Mapped[str] = mapped_column(String(300), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    #: Recorded by mistake. Kept, and counts for nothing.
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    undone_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (CheckConstraint("amount > 0", name="ck_bill_payment_amount"),)


class CashBalance(Base):
    """What all company bank accounts held together at the end of a day."""

    __tablename__ = "cash_balances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    on: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: The statement or screen it was read from.
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (UniqueConstraint("on", "currency", name="uq_cash_balance_day"),)
