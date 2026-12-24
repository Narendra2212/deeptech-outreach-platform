"""Tables of the project plan.

A milestone holds its deadline, cost and proof. Designs, parts lists, test data
and design changes belong to the engineering software and are not kept here.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow

MONEY = Numeric(20, 2)
MOST_MILESTONES = 100


class ProjectKind(StrEnum):
    PROTOTYPE = "prototype"
    GRANT = "grant"
    PILOT = "pilot"
    FUNDRAISING = "fundraising"
    SALES = "sales"
    MARKETING = "marketing"
    EVENT = "event"
    COMPANY = "company"
    OTHER = "other"


class ProjectState(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class MilestoneState(StrEnum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    #: The proof is in, and another person is checking it.
    PENDING_APPROVAL = "pending_approval"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Project(Base, Stamped):
    __tablename__ = "prototype_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[ProjectKind] = mapped_column(
        str_enum(ProjectKind),
        nullable=False,
        default=ProjectKind.PROTOTYPE,
        server_default=ProjectKind.PROTOTYPE.value,
    )
    #: Its tasks go to this team when nobody is named.
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    state: Mapped[ProjectState] = mapped_column(
        str_enum(ProjectState), nullable=False, default=ProjectState.ACTIVE, index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: The grant that pays for it, if one does.
    grant_application_id: Mapped[int | None] = mapped_column(
        ForeignKey("grant_applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    milestones: Mapped[list[Milestone]] = relationship(
        back_populates="project", lazy="selectin", order_by="(Milestone.due_on, Milestone.id)"
    )

    __mapper_args__ = {"version_id_col": version}


class ProjectMember(Base):
    """Sees the project's tasks and can be given some, whatever their role."""

    __tablename__ = "project_members"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("prototype_projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Milestone(Base, Stamped):
    __tablename__ = "project_milestones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("prototype_projects.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    #: What must be true for it to be finished. The proof is judged against this.
    done_when: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[MilestoneState] = mapped_column(
        str_enum(MilestoneState), nullable=False, default=MilestoneState.PLANNED, index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    #: The first date agreed, so that slipping stays visible.
    first_due_on: Mapped[date] = mapped_column(Date, nullable=False)
    planned_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    grant_milestone_id: Mapped[int | None] = mapped_column(
        ForeignKey("grant_milestones.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    #: How the condition was met, in words. The files are in ``proofs``.
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The wording investors may be given, and who agreed to it.
    investor_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    investor_cleared_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    project: Mapped[Project] = relationship(back_populates="milestones", lazy="joined")
    waits_for: Mapped[list[Milestone]] = relationship(
        secondary="milestone_dependencies",
        primaryjoin="Milestone.id == MilestoneDependency.milestone_id",
        secondaryjoin="Milestone.id == MilestoneDependency.waits_for_id",
        lazy="selectin",
        # Follows a whole chain at once. A project has no more milestones than this.
        join_depth=MOST_MILESTONES,
        order_by="Milestone.id",
    )
    proofs: Mapped[list[MilestoneProof]] = relationship(
        lazy="selectin", order_by="MilestoneProof.id"
    )

    __table_args__ = (CheckConstraint("planned_cost >= 0", name="ck_milestone_planned_cost"),)
    __mapper_args__ = {"version_id_col": version}


class MilestoneDependency(Base):
    __tablename__ = "milestone_dependencies"

    milestone_id: Mapped[int] = mapped_column(
        ForeignKey("project_milestones.id", ondelete="CASCADE"), primary_key=True
    )
    waits_for_id: Mapped[int] = mapped_column(
        ForeignKey("project_milestones.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    __table_args__ = (
        CheckConstraint("milestone_id <> waits_for_id", name="ck_milestone_not_itself"),
    )


class MilestoneProof(Base):
    """A file, or the place where a larger record is kept."""

    __tablename__ = "milestone_proofs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    milestone_id: Mapped[int] = mapped_column(
        ForeignKey("project_milestones.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    location: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(200), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("milestone_id", "sha256", name="uq_milestone_proof_file"),
        CheckConstraint(
            "location IS NOT NULL OR filename IS NOT NULL", name="ck_milestone_proof_has_one"
        ),
    )
