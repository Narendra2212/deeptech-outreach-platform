from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import JSON, Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import Stamped, str_enum


class PaperState(StrEnum):
    #: Worked out again every day until somebody edits or uses it.
    NEW = "new"
    EDITED = "edited"
    USED = "used"
    DISMISSED = "dismissed"


class PreparedPaper(Base, Stamped):
    __tablename__ = "prepared_papers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    #: What it is about, where there is one for each, such as a grant.
    subject: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    #: Who may read it. Changing it takes the write permission of the same area.
    needs: Mapped[str] = mapped_column(String(80), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    #: What to check or add, for whoever finishes it. Not part of the text.
    gaps: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    state: Mapped[PaperState] = mapped_column(
        str_enum(PaperState), nullable=False, default=PaperState.NEW
    )
    #: When the records were read.
    as_of: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("kind", "subject", "starts_on", name="uq_prepared_paper_once"),
    )
    __mapper_args__ = {"version_id_col": version}
