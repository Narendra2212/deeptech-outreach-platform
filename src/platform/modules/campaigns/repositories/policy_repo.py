"""SQLAlchemy repository for per-area SendingPolicy settings."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.outreach.models import SendingMode, SendingPolicy
from src.platform.modules.campaigns.domain import SendingPolicyEntity


class SqlAlchemySendingPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: SendingPolicy) -> SendingPolicyEntity:
        return SendingPolicyEntity(
            area=row.area,  # type: ignore[arg-type]
            mode=row.mode.value,  # type: ignore[arg-type]
            new_people_a_day=row.new_people_a_day,
            reason=row.reason,
            changed_by=row.changed_by,
            changed_at=row.changed_at,
        )

    async def list_all(self) -> list[SendingPolicyEntity]:
        rows = (await self._session.scalars(select(SendingPolicy))).all()
        return [self._to_entity(r) for r in rows]

    async def get_by_area(self, area: str) -> SendingPolicyEntity | None:
        row = await self._session.get(SendingPolicy, area)
        return self._to_entity(row) if row else None

    async def upsert(self, entity: SendingPolicyEntity) -> SendingPolicyEntity:
        row = await self._session.get(SendingPolicy, entity.area)
        if row is None:
            row = SendingPolicy(
                area=entity.area,
                mode=SendingMode(entity.mode),
                new_people_a_day=entity.new_people_a_day,
                reason=entity.reason,
                changed_by=entity.changed_by,
                changed_at=entity.changed_at,
            )
            self._session.add(row)
        else:
            row.mode = SendingMode(entity.mode)
            row.new_people_a_day = entity.new_people_a_day
            row.reason = entity.reason
            row.changed_by = entity.changed_by
            row.changed_at = entity.changed_at
        await self._session.flush()
        return self._to_entity(row)
