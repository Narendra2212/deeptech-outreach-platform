"""What people add to investor and customer records: tags, own fields and saved lists."""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models import Base
from src.database.types import Stamped, str_enum


class RecordKind(StrEnum):
    INVESTOR = "investor"
    INVESTOR_PERSON = "investor_person"
    COMPANY = "company"
    CONTACT = "contact"


class FieldType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    CHOICE = "choice"


class CrmTag(Base, Stamped):
    __tablename__ = "crm_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RecordKind] = mapped_column(str_enum(RecordKind), nullable=False)
    record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    tag: Mapped[str] = mapped_column(String(60), nullable=False, index=True)

    __table_args__ = (UniqueConstraint("kind", "record_id", "tag", name="uq_crm_tag_once"),)


class CrmField(Base, Stamped):
    """A field the company added for itself."""

    __tablename__ = "crm_fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RecordKind] = mapped_column(str_enum(RecordKind), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[FieldType] = mapped_column(str_enum(FieldType), nullable=False)
    options: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: Hidden rather than deleted, so nothing written in it is lost.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (UniqueConstraint("kind", "label", name="uq_crm_field_label"),)


class CrmValue(Base, Stamped):
    __tablename__ = "crm_values"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    field_id: Mapped[int] = mapped_column(
        ForeignKey("crm_fields.id", ondelete="CASCADE"), nullable=False
    )
    record_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (UniqueConstraint("field_id", "record_id", name="uq_crm_value_once"),)


class CrmList(Base, Stamped):
    """A saved search. Its members are looked up each time, never stored."""

    __tablename__ = "crm_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RecordKind] = mapped_column(str_enum(RecordKind), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    query: Mapped[str | None] = mapped_column(String(200), nullable=True)
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (UniqueConstraint("kind", "name", name="uq_crm_list_name"),)


class CrmSeparate(Base, Stamped):
    """Two records that look alike, and that a person says are not the same."""

    __tablename__ = "crm_separate"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RecordKind] = mapped_column(str_enum(RecordKind), nullable=False)
    first_id: Mapped[int] = mapped_column(Integer, nullable=False)
    second_id: Mapped[int] = mapped_column(Integer, nullable=False)
    said_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (
        UniqueConstraint("kind", "first_id", "second_id", name="uq_crm_separate_once"),
    )
