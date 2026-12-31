"""Pure application service for the Grants bounded context (zero SQLAlchemy/FastAPI)."""

from __future__ import annotations

from src.platform.modules.grants.contracts import (
    GrantApplicationEntity,
    GrantBudgetSummaryEntity,
    GrantsRepositoryPort,
)


class GrantsService:
    def __init__(self, repo: GrantsRepositoryPort) -> None:
        self._repo = repo

    async def list_applications(
        self,
        *,
        state: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[GrantApplicationEntity], int]:
        return await self._repo.list_applications(state=state, limit=limit, cursor=cursor)

    async def get_budget_summary(self, application_id: int) -> GrantBudgetSummaryEntity:
        return await self._repo.get_budget_summary(application_id)
