"""Append-only record of who did what."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.models import AuditEvent

if TYPE_CHECKING:
    from src.core.identity import Principal


def json_safe(value: Any) -> Any:
    """Make a value storable as JSON without rounding decimals."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [json_safe(v) for v in value]
    if value is None or isinstance(value, str | int | bool | float):
        return value
    return str(value)


def record(
    session: AsyncSession,
    by: Principal,
    action: str,
    entity_type: str,
    entity_id: Any,
    changes: dict | None = None,
    reason: str | None = None,
) -> None:
    """Add an audit event to the caller's transaction.

    Same transaction on purpose: a change and its record commit together or
    neither does.
    """
    session.add(
        AuditEvent(
            actor=by.name,
            actor_verified=by.verified,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            changes=json_safe(changes) if changes else None,
            reason=reason,
        )
    )


def apply_changes(entity: Any, values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set attributes, returning only what actually changed, for :func:`record`."""
    changes: dict[str, dict[str, Any]] = {}
    for name, value in values.items():
        old = getattr(entity, name)
        if old != value:
            changes[name] = {"from": old, "to": value}
            setattr(entity, name, value)
    return changes
