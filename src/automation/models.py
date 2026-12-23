"""Settings and history of the scheduled jobs."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    #: Failed, and will be tried again.
    FAILED = "failed"
    #: Failed for good. Waits for a person.
    DEAD = "gave_up"
    #: A person looked at a run that gave up, and closed it.
    CLOSED = "closed"


class Trigger(StrEnum):
    SCHEDULE = "schedule"
    RETRY = "retry"
    PERSON = "person"


class AutomationSetting(Base, Stamped):
    """Whether a job runs, and when. The jobs themselves are in the code."""

    __tablename__ = "automation_settings"

    job: Mapped[str] = mapped_column(String(80), primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: A five-field cron line in the company's time zone. Empty means the built-in one.
    schedule: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: The moment up to which the schedule has been acted on.
    checked_until: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(320), nullable=True)


class AutomationRun(Base):
    """One attempt at one job."""

    __tablename__ = "automation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(80), nullable=False)
    trigger: Mapped[Trigger] = mapped_column(str_enum(Trigger), nullable=False)
    is_dry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state: Mapped[RunState] = mapped_column(
        str_enum(RunState), nullable=False, default=RunState.QUEUED
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    retry_of: Mapped[int | None] = mapped_column(
        ForeignKey("automation_runs.id", ondelete="SET NULL"), nullable=True
    )
    requested_by: Mapped[str] = mapped_column(String(320), nullable=False)
    queued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    closed_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_automation_runs_history", "job", "id"),
        # The database refuses a second copy of a job while one is running.
        Index(
            "uq_automation_one_running",
            "job",
            unique=True,
            postgresql_where=text("state = 'running'"),
        ),
    )
