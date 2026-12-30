"""Outbox writer and relay with FOR UPDATE SKIP LOCKED."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
import random

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.types import utcnow
from src.platform.outbox.models import OutboxEvent
from src.utils.logging import get_logger

logger = get_logger(__name__)

OutboxHandler = Callable[[OutboxEvent], Awaitable[None]]


class OutboxWriter:
    """Writes durable outbox events inside the caller's active transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def publish(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str | int,
        payload: dict,
        dedupe_key: str,
    ) -> OutboxEvent:
        existing = await self._session.scalar(
            select(OutboxEvent).where(OutboxEvent.dedupe_key == dedupe_key)
        )
        if existing is not None:
            return existing
        row = OutboxEvent(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=str(aggregate_id),
            payload=payload,
            dedupe_key=dedupe_key,
            available_at=utcnow(),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
            return row
        except IntegrityError:
            raced = await self._session.scalar(
                select(OutboxEvent).where(OutboxEvent.dedupe_key == dedupe_key)
            )
            if raced is not None:
                return raced
            raise


class OutboxRelay:
    """Polls due outbox rows with SKIP LOCKED and dispatches to handlers."""

    def __init__(self, session: AsyncSession, *, max_attempts: int = 5) -> None:
        self._session = session
        self._max_attempts = max_attempts

    async def process_due(
        self,
        handlers: dict[str, OutboxHandler],
        *,
        batch_size: int = 25,
    ) -> dict[str, int]:
        now = utcnow()
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.processed_at.is_(None),
                OutboxEvent.available_at <= now,
                OutboxEvent.attempts < self._max_attempts,
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        rows = (await self._session.scalars(stmt)).all()
        processed = 0
        failed = 0
        for row in rows:
            handler = handlers.get(row.event_type)
            if handler is None:
                logger.warning("No outbox handler registered", event_type=row.event_type)
                continue
            row.attempts += 1
            try:
                await handler(row)
                row.processed_at = utcnow()
                row.last_error = None
                processed += 1
            except Exception as exc:  # noqa: BLE001
                base_secs = min(300, 10 * (2 ** min(row.attempts, 5)))
                backoff_secs = max(1.0, random.uniform(base_secs * 0.5, base_secs))
                row.available_at = utcnow() + timedelta(seconds=backoff_secs)
                row.last_error = str(exc)[:1000]
                failed += 1
                logger.warning(
                    "Outbox event delivery failed",
                    event_id=row.id,
                    event_type=row.event_type,
                    attempts=row.attempts,
                    error=str(exc),
                )
        await self._session.flush()
        return {"claimed": len(rows), "processed": processed, "failed": failed}
