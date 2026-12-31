"""Shared SQLAlchemy mixins and numeric column types."""

from datetime import datetime
from sqlalchemy import DateTime, Numeric
from sqlalchemy.orm import Mapped, mapped_column

#: Monetary precision. 18 integer digits with 2 decimal places covers any
#: plausible company figure without losing cents.
MONEY = Numeric(20, 2)

#: Share counts are whole numbers but can exceed a 32-bit integer, and
#: fractional shares arise in modelled rounds, so store them as Numeric too.
SHARES = Numeric(24, 6)

#: Ratios such as discounts and pool targets, stored as fractions of one.
RATIO = Numeric(12, 8)


class TimestampMixin:
    """Mixin for timestamp columns."""

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


