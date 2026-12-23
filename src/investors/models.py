"""Investor activity and the data room."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, deferred, mapped_column

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow
from src.sales.enums import ActivityKind, ReplyClass


class InvestorActivity(Base):
    """One entry on an investor's timeline."""

    __tablename__ = "investor_activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    kind: Mapped[ActivityKind] = mapped_column(str_enum(ActivityKind), nullable=False)
    firm_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_firms.id", ondelete="CASCADE"), nullable=True, index=True
    )
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_people.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(320), nullable=False)
    reply_class: Mapped[ReplyClass | None] = mapped_column(str_enum(ReplyClass), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(300), nullable=True, unique=True)


class FileAccess(StrEnum):
    #: The default. Cannot be shared with anyone outside.
    INTERNAL = "internal"
    #: Cleared by an approver for investors who are given a link.
    INVESTORS = "investors"


class DataRoomFile(Base, Stamped):
    __tablename__ = "data_room_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    access: Mapped[FileAccess] = mapped_column(
        str_enum(FileAccess), nullable=False, default=FileAccess.INTERNAL
    )
    cleared_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    uploaded_by: Mapped[str] = mapped_column(String(320), nullable=False)
    #: Set when it is replaced or no longer true. Links stop serving it at once.
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DataRoomLink(Base, Stamped):
    """Files disclosed to one named investor, for a limited time."""

    __tablename__ = "data_room_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_id: Mapped[int] = mapped_column(
        ForeignKey("investor_targets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipient: Mapped[str] = mapped_column(String(300), nullable=False)
    valid_days: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_by: Mapped[str] = mapped_column(String(320), nullable=False)
    #: Only the hash is kept. The link itself is shown once, when it is made.
    token_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DataRoomLinkFile(Base):
    __tablename__ = "data_room_link_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(
        ForeignKey("data_room_links.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_id: Mapped[int] = mapped_column(ForeignKey("data_room_files.id"), nullable=False)

    __table_args__ = (UniqueConstraint("link_id", "file_id", name="uq_link_file"),)


class DataRoomView(Base):
    """Someone opened a link, or downloaded a file through it."""

    __tablename__ = "data_room_views"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(
        ForeignKey("data_room_links.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_id: Mapped[int | None] = mapped_column(ForeignKey("data_room_files.id"), nullable=True)
    viewed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
