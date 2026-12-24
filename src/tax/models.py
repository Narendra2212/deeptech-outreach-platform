"""Tables for GST and TDS.

These are working papers. Rates and rules are typed in from an official source
and confirmed by a second person; none come with the platform.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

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
from src.database.types import Stamped, str_enum, utcnow
from src.spending.models import Bill

MONEY = Numeric(20, 2)
PERCENT = Numeric(7, 4)


class TaxKind(StrEnum):
    GST = "gst"
    TDS = "tds"


class Supply(StrEnum):
    """How a bill stands under GST."""

    TAXED = "taxed"
    #: The company itself owes the tax, not the vendor.
    REVERSE_CHARGE = "reverse_charge"
    #: Exempt, nil rated, or outside GST.
    NOT_TAXED = "not_taxed"
    #: The vendor is not registered, so no GST can be on the bill.
    UNREGISTERED = "unregistered"


class Credit(StrEnum):
    UNDECIDED = "undecided"
    ELIGIBLE = "eligible"
    BLOCKED = "blocked"


class Deduct(StrEnum):
    UNDECIDED = "undecided"
    DEDUCT = "deduct"
    NOT_NEEDED = "not_needed"


class TaxProfile(Base, Stamped):
    """The company's registrations. There is one row."""

    __tablename__ = "tax_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    legal_name: Mapped[str] = mapped_column(String(300), nullable=False)
    #: Empty until the company is registered.
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    gst_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    tan: Mapped[str | None] = mapped_column(String(10), nullable=True)
    #: Where finished papers are filed as evidence.
    gst_obligation_id: Mapped[int | None] = mapped_column(
        ForeignKey("compliance_obligations.id", ondelete="SET NULL"), nullable=True
    )
    tds_obligation_id: Mapped[int | None] = mapped_column(
        ForeignKey("compliance_obligations.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (CheckConstraint("id = 1", name="ck_tax_profile_one"),)


class TaxRate(Base, Stamped):
    """A rate for a time, with its source. Used only after a second person confirms it."""

    __tablename__ = "tax_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[TaxKind] = mapped_column(str_enum(TaxKind), nullable=False)
    #: The HSN or SAC code, or the section or payment code for TDS.
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    percent: Mapped[Decimal] = mapped_column(PERCENT, nullable=False)
    #: For TDS: below these nothing is deducted. Empty means from the first rupee.
    single_limit: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    yearly_limit: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    confirmed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("kind", "code", "starts_on", name="uq_tax_rate"),
        CheckConstraint("percent BETWEEN 0 AND 100", name="ck_tax_rate_percent"),
        CheckConstraint("ends_on IS NULL OR ends_on >= starts_on", name="ck_tax_rate_dates"),
    )


class TdsDeposit(Base):
    """A payment to the tax office that a person made, with its challan."""

    __tablename__ = "tax_deposits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    tax: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: Interest and late fees. Paid to the tax office, owed to no vendor.
    extra: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    challan: Mapped[str] = mapped_column(String(100), nullable=False)
    bsr_code: Mapped[str | None] = mapped_column(String(7), nullable=True)
    bank_reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    undone_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (CheckConstraint("tax > 0 AND extra >= 0", name="ck_tds_deposit_amounts"),)


class BillTax(Base, Stamped):
    """What a bill says about GST and what was decided about TDS. Amounts are in rupees."""

    __tablename__ = "tax_bill_details"

    bill_id: Mapped[int] = mapped_column(
        ForeignKey("spending_bills.id", ondelete="CASCADE"), primary_key=True
    )
    #: False while it is only the platform's suggestion.
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    #: Where a suggestion came from, in words.
    basis: Mapped[str | None] = mapped_column(String(300), nullable=True)

    supply: Mapped[Supply] = mapped_column(str_enum(Supply), nullable=False)
    vendor_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True, index=True)
    #: Two-digit state code of the place of supply.
    place: Mapped[str | None] = mapped_column(String(2), nullable=True)
    hsn_sac: Mapped[str | None] = mapped_column(String(8), nullable=True)
    taxable: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    cgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    cess: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    credit: Mapped[Credit] = mapped_column(
        str_enum(Credit), nullable=False, default=Credit.UNDECIDED
    )
    credit_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    tds: Mapped[Deduct] = mapped_column(str_enum(Deduct), nullable=False, default=Deduct.UNDECIDED)
    tds_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    tds_rate_id: Mapped[int | None] = mapped_column(ForeignKey("tax_rates.id"), nullable=True)
    #: The percentage used. Differs from the rate only with a reason, such as a
    #: vendor without a PAN or with a lower-deduction certificate.
    tds_percent: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    tds_base: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    tds_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    tds_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    deposit_id: Mapped[int | None] = mapped_column(
        ForeignKey("tax_deposits.id"), nullable=True, index=True
    )
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    bill: Mapped[Bill] = relationship(lazy="joined")
    rate: Mapped[TaxRate | None] = relationship(lazy="joined")
    deposit: Mapped[TdsDeposit | None] = relationship(lazy="joined")

    __mapper_args__ = {"version_id_col": version}

    @property
    def gst(self) -> Decimal:
        return self.cgst + self.sgst + self.igst + self.cess


class InvoiceState(StrEnum):
    ISSUED = "issued"
    CANCELLED = "cancelled"


class SalesInvoice(Base, Stamped):
    """A copy of an invoice issued in the accounts, so that GST can be worked out."""

    __tablename__ = "tax_invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Unlike a bill, the company's own numbers never repeat.
    number: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    customer: Mapped[str] = mapped_column(String(300), nullable=False)
    customer_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_orders.id"), nullable=True, index=True
    )
    #: "96" is outside India.
    place: Mapped[str] = mapped_column(String(2), nullable=False)
    hsn_sac: Mapped[str | None] = mapped_column(String(8), nullable=True)
    taxable: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    cess: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    state: Mapped[InvoiceState] = mapped_column(
        str_enum(InvoiceState), nullable=False, default=InvoiceState.ISSUED
    )
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)

    receipts: Mapped[list[InvoiceReceipt]] = relationship(
        lazy="selectin", order_by="InvoiceReceipt.id"
    )

    @property
    def gst(self) -> Decimal:
        return self.cgst + self.sgst + self.igst + self.cess

    @property
    def total(self) -> Decimal:
        return self.taxable + self.gst

    @property
    def left(self) -> Decimal:
        settled = (r.amount + r.withheld for r in self.receipts if r.undone_at is None)
        return self.total - sum(settled, Decimal(0))

    __table_args__ = (
        CheckConstraint(
            "taxable >= 0 AND cgst >= 0 AND sgst >= 0", name="ck_sales_invoice_amounts"
        ),
    )


class InvoiceReceipt(Base):
    """Money a customer paid. Entered from the bank statement, never assumed."""

    __tablename__ = "tax_invoice_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("tax_invoices.id"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: TDS the customer kept back and paid to the tax office for the company.
    withheld: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    bank_reference: Mapped[str] = mapped_column(String(300), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    undone_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (CheckConstraint("amount > 0 AND withheld >= 0", name="ck_invoice_receipt"),)


class PortalState(StrEnum):
    #: No bill in the platform fits it.
    NO_BILL = "no_bill"
    MATCHED = "matched"
    #: There is such a bill, and something differs.
    DIFFERS = "differs"
    #: A person looked at it and said why it stays without a bill.
    SETTLED = "settled"


class PortalEntry(Base):
    """One document a vendor reported to the GST portal, from the GSTR-2B statement."""

    __tablename__ = "tax_portal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    gstin: Mapped[str] = mapped_column(String(15), nullable=False)
    vendor: Mapped[str] = mapped_column(String(300), nullable=False)
    number: Mapped[str] = mapped_column(String(100), nullable=False)
    number_key: Mapped[str] = mapped_column(String(100), nullable=False)
    dated: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    taxable: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    sgst: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    igst: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cess: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    place: Mapped[str | None] = mapped_column(String(2), nullable=True)
    reverse_charge: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: What the portal itself says about the credit.
    credit_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    state: Mapped[PortalState] = mapped_column(
        str_enum(PortalState), nullable=False, default=PortalState.NO_BILL
    )
    bill_id: Mapped[int | None] = mapped_column(
        ForeignKey("spending_bills.id", ondelete="SET NULL"), nullable=True, index=True
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (
        UniqueConstraint("period", "kind", "gstin", "number_key", name="uq_portal_entry"),
    )


class PaperState(StrEnum):
    DRAFT = "draft"
    #: Approved by the accountant. The month is closed to changes.
    FINAL = "final"


class TaxPaper(Base, Stamped):
    """The working paper of one month. A return is filed by a person, elsewhere."""

    __tablename__ = "tax_papers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[TaxKind] = mapped_column(str_enum(TaxKind), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    state: Mapped[PaperState] = mapped_column(
        str_enum(PaperState), nullable=False, default=PaperState.DRAFT
    )
    #: Totals, rows and open questions as they stood when last worked out.
    content: Mapped[dict] = mapped_column(JSON, nullable=False)
    prepared_by: Mapped[str] = mapped_column(String(320), nullable=False)
    prepared_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    closed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (UniqueConstraint("kind", "period", name="uq_tax_paper"),)
