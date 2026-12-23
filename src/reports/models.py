"""The weekly report as it was prepared, and what management said about it."""

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, utcnow


class WeeklyReport(Base, Stamped):
    """One week, Monday to Sunday. Stored, so it still says later what was known then."""

    __tablename__ = "weekly_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    week_end: Mapped[date] = mapped_column(Date, nullable=False)
    #: When the figures were read. Balances and open work are as of then, not
    #: as of the end of the week.
    as_of: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    prepared_by: Mapped[str] = mapped_column(String(320), nullable=False)
    #: See ``src.reports.sections.Section``.
    sections: Mapped[list] = mapped_column(JSON, nullable=False)

    reviewed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    comments: Mapped[list["ReportComment"]] = relationship(
        lazy="selectin", order_by="ReportComment.id"
    )


class ReportComment(Base):
    """A remark on a section, or on the whole report. Never edited or removed."""

    __tablename__ = "weekly_report_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("weekly_reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Empty for the report as a whole.
    section: Mapped[str | None] = mapped_column(String(40), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
