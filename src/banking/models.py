"""Tables for bank statements.

A line is what the bank says happened. It is never edited; people only say what
it was. No passwords and no full account numbers are kept here.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow

MONEY = Numeric(20, 2)


class LineState(StrEnum):
    OPEN = "open"
    #: It is a payment or a receipt that is recorded in the platform.
    MATCHED = "matched"
    #: A person or a rule said what it was. There is no other record of it.
    EXPLAINED = "explained"


class Meaning(StrEnum):
    BANK_CHARGE = "bank_charge"
    INTEREST = "interest"
    TRANSFER = "transfer"
    TAX = "tax"
    SALARY = "salary"
    REFUND = "refund"
    CARD = "card"
    OWNER = "owner"
    OTHER = "other"


class BankAccount(Base, Stamped):
    __tablename__ = "bank_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    bank: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Enough to tell two accounts apart, and of no use to a thief.
    last_digits: Mapped[str] = mapped_column(String(4), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Lines come by themselves through the bank's authorised service.
    is_fed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Record a bill as paid without asking, when exactly one payable bill fits.
    records_payments: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: The statement is complete up to and including this day.
    covered_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    fed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (CheckConstraint("last_digits ~ '^[0-9]{4}$'", name="ck_bank_last_digits"),)
    __mapper_args__ = {"version_id_col": version}


class BankImport(Base):
    """One statement that was read in."""

    __tablename__ = "bank_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("bank_accounts.id"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    added: Mapped[int] = mapped_column(Integer, nullable=False)
    known: Mapped[int] = mapped_column(Integer, nullable=False)
    first_on: Mapped[date] = mapped_column(Date, nullable=False)
    last_on: Mapped[date] = mapped_column(Date, nullable=False)
    #: Where the running balance does not add up, in words.
    problem: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_by: Mapped[str] = mapped_column(String(320), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class BankRule(Base, Stamped):
    """What a line always is, when its text contains these words."""

    __tablename__ = "bank_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contains: Mapped[str] = mapped_column(String(200), nullable=False)
    #: ``in``, ``out`` or empty for both.
    direction: Mapped[str | None] = mapped_column(String(3), nullable=True)
    meaning: Mapped[Meaning] = mapped_column(str_enum(Meaning), nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (UniqueConstraint("contains", "direction", name="uq_bank_rule"),)


class BankLine(Base):
    __tablename__ = "bank_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), nullable=False)
    import_id: Mapped[int] = mapped_column(
        ForeignKey("bank_imports.id"), nullable=False, index=True
    )
    on: Mapped[date] = mapped_column(Date, nullable=False)
    #: Money in is positive, money out negative.
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: The same line in two overlapping statements has the same one.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    state: Mapped[LineState] = mapped_column(
        str_enum(LineState), nullable=False, default=LineState.OPEN, index=True
    )
    #: What it was matched to: a payment made, a grant instalment, an
    #: investment, or a customer's payment.
    record_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meaning: Mapped[Meaning | None] = mapped_column(str_enum(Meaning), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    settled_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped[BankAccount] = relationship(lazy="joined")

    __table_args__ = (
        UniqueConstraint("account_id", "fingerprint", name="uq_bank_line"),
        # One payment appears once at the bank.
        Index("uq_bank_line_record", "record_kind", "record_id", unique=True),
        Index("ix_bank_lines_day", "account_id", "on"),
        CheckConstraint("amount <> 0", name="ck_bank_line_amount"),
    )
