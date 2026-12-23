"""The company profile, kept as dated statements rather than one editable row."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import str_enum, utcnow


class FactStatus(StrEnum):
    #: Checked by a person against a document or an official page.
    VERIFIED = "verified"
    #: Said, but nobody has checked it yet.
    UNVERIFIED = "unverified"
    ASSUMPTION = "assumption"
    #: What the company intends, not what is so.
    PLAN = "plan"


class CompanyFact(Base):
    """One version of one statement. A change adds a version; none is edited."""

    __tablename__ = "company_facts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Null when the statement was withdrawn.
    value: Mapped[Any] = mapped_column(JSON(none_as_null=True), nullable=True)
    status: Mapped[FactStatus] = mapped_column(str_enum(FactStatus), nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    #: The date it was true on, or was checked on.
    as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("key", "version", name="uq_company_fact_version"),
        # One current version of each statement, whatever the application does.
        Index(
            "uq_company_fact_current",
            "key",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
    )
