"""Column helpers shared by the company-operations models."""

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

__all__ = ["Stamped", "str_enum", "utcnow"]


def utcnow() -> datetime:
    """Naive UTC, matching the DateTime columns used across the schema."""
    return datetime.now(UTC).replace(tzinfo=None)


def str_enum(enum_cls: type[StrEnum], length: int = 40) -> SQLEnum:
    """Store an enum by *value* in a VARCHAR, validated by SQLAlchemy.

    The earlier models use native PostgreSQL enums, where adding a stage means
    ``ALTER TYPE`` -- which cannot run inside a transaction block together with
    a use of the new value. These workflows are expected to gain stages, so
    they are stored as text and validated in the application instead.
    """
    return SQLEnum(
        enum_cls,
        native_enum=False,
        create_constraint=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
    )


class Stamped:
    """Creation and modification times, in naive UTC."""

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
