"""Marketing content.

A *run* is one brief. It produces several *outputs*, each written, checked,
approved and published on its own, so one that fails does not stop the others.
The arrangement is ported from the content pipeline of VyomQuant Growth OS.
"""

from datetime import date
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum


class Format(StrEnum):
    POST = "post"
    ARTICLE = "article"
    CAROUSEL = "carousel"
    #: A script with a shot list. The film itself is made by a person.
    VIDEO_SCRIPT = "video_script"


class OutputState(StrEnum):
    #: Waiting for its first draft.
    PENDING = "pending"
    FAILED = "failed"
    DRAFT = "draft"
    #: The exact text is with an approver, or approved.
    SUBMITTED = "submitted"
    #: A person put it online and recorded where.
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class _Brief:
    """What a run and a plan have in common."""

    angle: Mapped[str] = mapped_column(String(40), nullable=False)
    audience: Mapped[str | None] = mapped_column(String(300), nullable=True)
    call_to_action: Mapped[str | None] = mapped_column(String(300), nullable=True)
    link: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    theme: Mapped[str] = mapped_column(String(40), nullable=False)
    formats: Mapped[list] = mapped_column(JSON, nullable=False)
    channels: Mapped[list] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)


class ContentPlan(Base, Stamped, _Brief):
    """Topics to write about in turn. It makes drafts and publishes nothing."""

    __tablename__ = "content_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    topics: Mapped[list] = mapped_column(JSON, nullable=False)
    #: How many topics have been used.
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    every_days: Mapped[int] = mapped_column(Integer, nullable=False)
    next_on: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_products.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (CheckConstraint("every_days BETWEEN 1 AND 90", name="ck_plan_every"),)


class ContentRun(Base, Stamped, _Brief):
    __tablename__ = "content_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic: Mapped[str] = mapped_column(String(300), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What the text may rest on: [{"text", "source_url"}], from the person.
    points: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: The company facts and claims as they stood when it was last written.
    facts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_products.id", ondelete="SET NULL"), nullable=True
    )
    plan_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )

    outputs: Mapped[list["ContentOutput"]] = relationship(
        back_populates="run", lazy="selectin", order_by="ContentOutput.id"
    )


class ContentOutput(Base, Stamped):
    __tablename__ = "content_outputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("content_runs.id"), nullable=False, index=True)
    format: Mapped[Format] = mapped_column(str_enum(Format), nullable=False)
    channel: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[OutputState] = mapped_column(
        str_enum(OutputState), nullable=False, default=OutputState.PENDING, index=True
    )
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: "template", the name of a language model, or the person who last edited it.
    written_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    #: Why the last attempt failed, or what was set aside.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    published_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    run: Mapped[ContentRun] = relationship(back_populates="outputs", lazy="joined")
    results: Mapped[list["ContentResult"]] = relationship(
        lazy="selectin", order_by="ContentResult.on_date"
    )

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("run_id", "format", "channel", name="uq_content_output_slot"),
        CheckConstraint(
            "state <> 'published' OR published_on IS NOT NULL", name="ck_output_published"
        ),
    )


class ContentResult(Base, Stamped):
    """Totals a person read off the platform on a day. Empty means not known."""

    __tablename__ = "content_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    output_id: Mapped[int] = mapped_column(
        ForeignKey("content_outputs.id"), nullable=False, index=True
    )
    on_date: Mapped[date] = mapped_column(Date, nullable=False)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reactions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enquiries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    entered_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (UniqueConstraint("output_id", "on_date", name="uq_content_result_day"),)
