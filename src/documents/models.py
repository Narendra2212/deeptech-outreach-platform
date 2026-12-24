"""Tables for company documents.

A stored version never changes; a new one is added beside it. A document is
confidential unless someone decides otherwise, and it never reaches the data
room by itself.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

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
from src.database.types import Stamped, str_enum


class DocumentKind(StrEnum):
    CONTRACT = "contract"
    NDA = "nda"
    IP = "intellectual_property"
    COMPANY = "company_paper"
    EMPLOYMENT = "employment"
    INSURANCE = "insurance"
    LICENCE = "licence"
    POLICY = "policy"
    OTHER = "other"


class DocumentState(StrEnum):
    DRAFT = "draft"
    IN_FORCE = "in_force"
    ENDED = "ended"


class DocumentAccess(StrEnum):
    #: Everyone who may read company documents.
    COMPANY = "company"
    #: Its owner, the people named on it, and the founders.
    CONFIDENTIAL = "confidential"


class CompanyDocument(Base, Stamped):
    __tablename__ = "company_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    kind: Mapped[DocumentKind] = mapped_column(str_enum(DocumentKind), nullable=False, index=True)
    state: Mapped[DocumentState] = mapped_column(
        str_enum(DocumentState), nullable=False, default=DocumentState.DRAFT, index=True
    )
    access: Mapped[DocumentAccess] = mapped_column(
        str_enum(DocumentAccess), nullable=False, default=DocumentAccess.CONFIDENTIAL
    )
    #: The other party, or the office that issued it.
    party: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: The number the other side knows it by, such as a patent application number.
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: What a reader needs to know, written by a person.
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("prototype_projects.id", ondelete="SET NULL"), nullable=True
    )
    signed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: Expiry, or the day a renewal or fee is due.
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    #: The last day to cancel or renew before it runs on or runs out.
    notice_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    renews_itself: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    remind_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    ended_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    versions: Mapped[list[DocumentVersion]] = relationship(
        lazy="selectin", order_by="DocumentVersion.number"
    )
    readers: Mapped[list[DocumentReader]] = relationship(
        lazy="selectin", order_by="DocumentReader.user_id", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("remind_days BETWEEN 1 AND 365", name="ck_document_remind_days"),
    )
    __mapper_args__ = {"version_id_col": version}


class DocumentVersion(Base):
    __tablename__ = "company_document_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("company_documents.id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    is_signed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Emptied only when a founder removes a file that should never have been
    #: stored. The record that it existed stays.
    content: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    removed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("document_id", "number", name="uq_company_document_version"),
    )


class DocumentReader(Base):
    """A person allowed to see one confidential document."""

    __tablename__ = "company_document_readers"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("company_documents.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    can_change: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
