"""SQLAlchemy repository for Do-Not-Contact suppressions."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import SuppressionScope, SuppressionSource
from src.database.models import Suppression
from src.platform.modules.campaigns.domain import SuppressionEntity
from src.platform.utils.domain import normalize_domain, normalize_email


class SqlAlchemySuppressionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: Suppression) -> SuppressionEntity:
        return SuppressionEntity(
            id=row.id,
            scope=row.scope.value if hasattr(row.scope, "value") else str(row.scope),  # type: ignore[arg-type]
            value=row.value,
            reason=row.reason or "",
            is_active=bool(row.active),
            created_at=row.created_at,
        )

    async def list_active(self, *, limit: int = 500) -> list[SuppressionEntity]:
        stmt = (
            select(Suppression)
            .where(Suppression.active.is_(True))
            .order_by(Suppression.created_at.desc())
            .limit(limit)
        )
        rows = (await self._session.scalars(stmt)).all()
        return [self._to_entity(r) for r in rows]

    async def get_active_sets(self) -> tuple[set[str], set[str]]:
        items = await self.list_active(limit=2000)
        emails: set[str] = set()
        domains: set[str] = set()
        for item in items:
            if item.scope == "email":
                emails.add(normalize_email(item.value))
            else:
                domains.add(normalize_domain(item.value))
        return emails, domains

    async def add(self, entity: SuppressionEntity) -> SuppressionEntity:
        normalized = (
            normalize_email(entity.value)
            if entity.scope == "email"
            else normalize_domain(entity.value)
        )
        existing = await self._session.scalar(
            select(Suppression).where(
                Suppression.scope == SuppressionScope(entity.scope),
                Suppression.normalized_value == normalized,
            )
        )
        if existing is not None:
            existing.active = True
            existing.reason = entity.reason
            await self._session.flush()
            return self._to_entity(existing)

        row = Suppression(
            scope=SuppressionScope(entity.scope),
            value=normalized,
            normalized_value=normalized,
            source=SuppressionSource.MANUAL,
            reason=entity.reason,
            active=True,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_entity(row)

    async def lift(self, suppression_id: int, *, reason: str, actor: str) -> SuppressionEntity | None:
        row = await self._session.get(Suppression, suppression_id)
        if row is None:
            return None
        row.active = False
        row.reason = f"{row.reason} [lifted by {actor}: {reason}]"
        await self._session.flush()
        return self._to_entity(row)
