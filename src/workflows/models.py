"""Rules a person switched on, and what each one did."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import Stamped, utcnow


class WorkflowRule(Base, Stamped):
    __tablename__ = "workflow_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    #: The ready recipe it began as.
    recipe: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    trigger: Mapped[str] = mapped_column(String(80), nullable=False)
    #: For rules about a date: days after it, or before it when negative.
    days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: [{"field", "op", "value"}], all of which must hold.
    conditions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: [{"title", "after_days", "done_when"}]
    steps: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: Give the tasks to whoever looks after the record.
    to_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Otherwise, or if nobody does, to this person.
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    #: Otherwise to this team, which shares its work out as it was set up to.
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), nullable=True
    )
    #: Also tell everyone who may read such records.
    tell: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enabled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    #: Events up to here were looked at.
    checked_until: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class WorkflowRun(Base):
    """One thing a rule answered. The key keeps it from answering twice."""

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_id: Mapped[int] = mapped_column(
        ForeignKey("workflow_rules.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    record: Mapped[str] = mapped_column(String(500), nullable=False)
    link: Mapped[str] = mapped_column(String(300), nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (UniqueConstraint("rule_id", "key", name="uq_workflow_run_once"),)
