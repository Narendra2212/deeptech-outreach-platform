"""The compliance register.

An *obligation* is a requirement that may apply to the company. Each time it
falls due is a *filing*, though it may be a renewal or a meeting rather than a
form. Nothing here states what the law is: the rule, its source and whether it
applies are recorded by people, and reviewed by a professional.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow

if TYPE_CHECKING:
    from src.core.models import User


class Category(StrEnum):
    CORPORATE = "corporate"
    TAX = "tax"
    EMPLOYMENT = "employment"
    CONTRACT = "contract"
    INTELLECTUAL_PROPERTY = "intellectual_property"
    LICENCE = "licence"
    INSURANCE = "insurance"
    RECOGNITION = "recognition"
    DRONE = "drone"
    OTHER = "other"


class Applicability(StrEnum):
    UNDETERMINED = "undetermined"
    APPLIES = "applies"
    DOES_NOT_APPLY = "does_not_apply"


class Profession(StrEnum):
    CHARTERED_ACCOUNTANT = "chartered_accountant"
    COMPANY_SECRETARY = "company_secretary"
    LAWYER = "lawyer"
    REGULATORY_CONSULTANT = "regulatory_consultant"


class FilingState(StrEnum):
    OPEN = "open"
    #: Handed to the reviewer.
    PREPARED = "prepared"
    REVIEWED = "reviewed"
    #: A person submitted it, and the acknowledgement is on file.
    COMPLETED = "completed"


class EvidenceKind(StrEnum):
    SUPPORTING = "supporting"
    #: Proof that it was submitted, which can only exist after the review.
    ACKNOWLEDGEMENT = "acknowledgement"


class Obligation(Base, Stamped):
    __tablename__ = "compliance_obligations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement: Mapped[str] = mapped_column(String(300), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[Category] = mapped_column(str_enum(Category), nullable=False, index=True)
    jurisdiction: Mapped[str] = mapped_column(String(200), nullable=False)
    authority: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: The specific act, section or notification.
    rule: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    #: When a person last checked the rule against its source.
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    applicability: Mapped[Applicability] = mapped_column(
        str_enum(Applicability), nullable=False, default=Applicability.UNDETERMINED, index=True
    )
    applicability_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    assessed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    applicability_review: Mapped[str | None] = mapped_column(Text, nullable=True)
    applicability_reviewed_by: Mapped[str | None] = mapped_column(String(500), nullable=True)
    applicability_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    profession: Mapped[Profession | None] = mapped_column(str_enum(Profession), nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    next_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    recurs_every_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The date the repeats are counted from, so 31 January does not drift to 28.
    repeats_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    notice_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    #: When a certificate, policy or registration lapses.
    renews_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    #: Which entry of the starter list this came from.
    starter_key: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    owner: Mapped[Optional["User"]] = relationship(foreign_keys=[owner_id], lazy="joined")
    reviewer: Mapped[Optional["User"]] = relationship(foreign_keys=[reviewer_id], lazy="joined")
    filings: Mapped[list["Filing"]] = relationship(
        back_populates="obligation", lazy="selectin", order_by="Filing.due_on.desc()"
    )
    evidence: Mapped[list["Evidence"]] = relationship(lazy="selectin", order_by="Evidence.id")

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        CheckConstraint("recurs_every_months BETWEEN 1 AND 120", name="ck_obligation_recurs"),
        CheckConstraint("notice_days BETWEEN 0 AND 365", name="ck_obligation_notice"),
    )


class Filing(Base, Stamped):
    __tablename__ = "compliance_filings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    obligation_id: Mapped[int] = mapped_column(
        ForeignKey("compliance_obligations.id"), nullable=False, index=True
    )
    #: What it covers, e.g. "April 2027" or "FY 2026-27".
    period: Mapped[str | None] = mapped_column(String(100), nullable=True)
    due_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    #: False when the date was worked out from the last one. Authorities move
    #: dates, so a person confirms it before work is handed over.
    due_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    state: Mapped[FilingState] = mapped_column(
        str_enum(FilingState), nullable=False, default=FilingState.OPEN, index=True
    )

    prepared_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    preparation_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    completed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    obligation: Mapped[Obligation] = relationship(back_populates="filings", lazy="joined")

    __table_args__ = (UniqueConstraint("obligation_id", "due_on", name="uq_filing_due"),)


class Evidence(Base):
    """A document on file. Never deleted; a wrong one is withdrawn with a reason."""

    __tablename__ = "compliance_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    obligation_id: Mapped[int] = mapped_column(
        ForeignKey("compliance_obligations.id"), nullable=False, index=True
    )
    filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("compliance_filings.id"), nullable=True, index=True
    )
    kind: Mapped[EvidenceKind] = mapped_column(str_enum(EvidenceKind), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    #: Where it is kept, when the file itself is not stored here.
    location: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(200), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    withdrawn_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("(location IS NULL) <> (content IS NULL)", name="ck_evidence_one_place"),
    )
