"""Thin FastAPI Router for Layered Grants API v2 (/api/v2/grants/*)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from src.dashboard.backend.deps import ManagedSession
from src.platform.modules.grants.repository import SqlAlchemyGrantsRepository
from src.platform.modules.grants.schemas import (
    GrantApplicationDTO,
    GrantBudgetLineDTO,
    GrantBudgetSummaryResponse,
    GrantListResponse,
)
from src.platform.modules.grants.service import GrantsService
from src.platform.security.policies import Action, Section, require_policy

router = APIRouter(prefix="/api/v2/grants", tags=["grants-v2"])


def _svc(session: ManagedSession) -> GrantsService:
    return GrantsService(SqlAlchemyGrantsRepository(session))


@router.get(
    "/applications",
    response_model=GrantListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.GRANTS))],
)
async def list_grant_applications(
    session: ManagedSession,
    state: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> GrantListResponse:
    items, total = await _svc(session).list_applications(state=state, limit=limit, cursor=cursor)
    next_cursor = items[-1].id if len(items) == limit else None
    return GrantListResponse(
        items=[GrantApplicationDTO(**a.__dict__) for a in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )


@router.get(
    "/applications/{application_id}/summary",
    response_model=GrantBudgetSummaryResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.GRANTS))],
)
async def get_grant_budget_summary(
    application_id: int,
    session: ManagedSession,
) -> GrantBudgetSummaryResponse:
    summary = await _svc(session).get_budget_summary(application_id)
    return GrantBudgetSummaryResponse(
        application_id=summary.application_id,
        programme=summary.programme,
        currency=summary.currency,
        sanctioned_total=summary.sanctioned_total,
        spent_total=summary.spent_total,
        remaining_total=summary.remaining_total,
        lines=[GrantBudgetLineDTO(**ln.__dict__) for ln in summary.lines],
    )
