"""Links between platform records and the ERPNext documents made from them."""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.connection import Base
from src.database.types import utcnow


class ErpLink(Base):
    """One platform record's counterpart in ERPNext.

    No amount, quantity or status is copied here. ERPNext is the only place
    those live, so there is nothing to drift.
    """

    __tablename__ = "erp_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(140), nullable=False)
    doctype: Mapped[str] = mapped_column(String(140), nullable=False)
    docname: Mapped[str] = mapped_column(String(140), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "doctype", name="uq_erp_link"),
        UniqueConstraint("doctype", "docname", name="uq_erp_document"),
    )
