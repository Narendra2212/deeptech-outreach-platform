"""Research a worker does for fundraising and grants, and research that repeats."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow


class WorkKind(StrEnum):
    #: Search the web for investors that suit a round, then read and judge each.
    FIND_INVESTORS = "find_investors"
    #: Read and judge investors already recorded.
    READ_INVESTORS = "read_investors"
    #: Write the round's summary for investors from the recorded facts.
    WRITE_PITCH = "write_pitch"
    FIND_GRANTS = "find_grants"
    #: Read programmes already recorded once more.
    READ_GRANTS = "read_grants"
    #: Write every section of an application, check it, and improve it.
    WRITE_APPLICATION = "write_application"


class WorkState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    STOPPING = "stopping"
    DONE = "done"
    FAILED = "failed"


class FundingWork(Base, Stamped):
    """One piece of background work, and what came of it."""

    __tablename__ = "funding_work"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[WorkKind] = mapped_column(str_enum(WorkKind), nullable=False)
    #: What it is about: ``round:3``, ``pitch:3``, ``grants`` or ``application:5``.
    subject: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    brief: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    state: Mapped[WorkState] = mapped_column(
        str_enum(WorkState), nullable=False, default=WorkState.QUEUED
    )
    step: Mapped[str] = mapped_column(Text, nullable=False, default="Waiting to start")
    done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: What was left out, and why.
    notes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    results: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    started_by: Mapped[str] = mapped_column(String(320), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    plan_id: Mapped[int | None] = mapped_column(
        ForeignKey("funding_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: The last sign of life. Without one for a while, the worker is gone.
    seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        # Two workers on one subject would find and pay for the same things twice.
        Index(
            "uq_funding_work_active",
            "subject",
            unique=True,
            postgresql_where=text("state IN ('queued', 'running', 'stopping')"),
        ),
    )


class PlanKind(StrEnum):
    INVESTORS = "investors"
    GRANTS = "grants"


class FundingPlan(Base, Stamped):
    """A search that repeats by itself, because a person switched it on."""

    __tablename__ = "funding_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[PlanKind] = mapped_column(str_enum(PlanKind), nullable=False)
    #: ``round:3`` or ``grants``. One plan each.
    subject: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    round_id: Mapped[int | None] = mapped_column(
        ForeignKey("fundraising_rounds.id", ondelete="CASCADE"), nullable=True
    )
    brief: Mapped[dict] = mapped_column(JSON, nullable=False)
    every_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    is_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Who agreed to what it costs.
    switched_on_by: Mapped[str] = mapped_column(String(320), nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
