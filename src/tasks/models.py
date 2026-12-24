"""What belongs to a task. The task itself is ``src.core.models.WorkItem``."""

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
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column

from src.core.enums import WorkPriority
from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow


def _task() -> Mapped[int]:
    return mapped_column(
        ForeignKey("work_items.id", ondelete="CASCADE"), nullable=False, index=True
    )


class TaskPerson(Base):
    """Somebody on a task beside the one responsible."""

    __tablename__ = "task_people"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    #: A helper works on it. A follower is told what happens.
    helps: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class TaskWait(Base):
    __tablename__ = "task_waits"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True
    )
    waits_for_id: Mapped[int] = mapped_column(
        ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    __table_args__ = (CheckConstraint("task_id <> waits_for_id", name="ck_task_not_itself"),)


class TaskComment(Base):
    __tablename__ = "task_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = _task()
    author: Mapped[str] = mapped_column(String(320), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class TaskCheck(Base):
    """A line of the checklist."""

    __tablename__ = "task_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = _task()
    text: Mapped[str] = mapped_column(String(500), nullable=False)
    done_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskFile(Base):
    __tablename__ = "task_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = _task()
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("task_id", "sha256", name="uq_task_file"),)


class TaskTime(Base):
    """Hours somebody spent, entered by themselves."""

    __tablename__ = "task_time"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = _task()
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    on: Mapped[date] = mapped_column("worked_on", Date, nullable=False, index=True)
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (CheckConstraint("hours > 0 AND hours <= 24", name="ck_task_time_hours"),)


class Every(StrEnum):
    DAY = "day"
    WORKDAY = "workday"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class RepeatingTask(Base, Stamped):
    """Makes a new task each time its day comes."""

    __tablename__ = "repeating_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    acceptance_criteria: Mapped[str | None] = mapped_column(Text, nullable=True)
    checks: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    labels: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    priority: Mapped[WorkPriority] = mapped_column(
        str_enum(WorkPriority), nullable=False, default=WorkPriority.MEDIUM
    )
    estimate_hours: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("prototype_projects.id", ondelete="CASCADE"), nullable=True
    )
    every: Mapped[Every] = mapped_column(str_enum(Every), nullable=False)
    #: The day of the first one. Later ones are counted from it, so the 31st stays the 31st.
    first_on: Mapped[date] = mapped_column(Date, nullable=False)
    next_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    days_to_do: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)


class Away(Base):
    """Days somebody is not at work. The reason is nobody's business here."""

    __tablename__ = "away_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)

    __table_args__ = (CheckConstraint("ends_on >= starts_on", name="ck_away_order"),)
