"""Thin FastAPI Router for Layered Fundraising API v2 (/api/v2/fundraising/*)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from src.dashboard.backend.deps import ManagedSession
from src.platform.modules.fundraising.repository import SqlAlchemyFundraisingRepository
from src.platform.modules.fundraising.schemas import (
    CreateInvestorFirmRequest,
    CreateInvestorPersonRequest,
    FundraisingRoundDTO,
    FundraisingRoundListResponse,
    InvestorFirmDTO,
    InvestorFirmListResponse,
    InvestorPersonDTO,
    InvestorPersonListResponse,
)
from src.platform.modules.fundraising.service import FundraisingService
from src.platform.security.policies import Action, Section, require_policy

router = APIRouter(prefix="/api/v2/fundraising", tags=["fundraising-v2"])


def _svc(session: ManagedSession) -> FundraisingService:
    return FundraisingService(SqlAlchemyFundraisingRepository(session))


@router.get(
    "/firms",
    response_model=InvestorFirmListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.FUNDRAISING))],
)
async def list_firms(
    session: ManagedSession,
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> InvestorFirmListResponse:
    items, total = await _svc(session).list_firms(search=search, limit=limit, cursor=cursor)
    next_cursor = items[-1].id if len(items) == limit else None
    return InvestorFirmListResponse(
        items=[InvestorFirmDTO(**f.__dict__) for f in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )


@router.post(
    "/firms",
    response_model=InvestorFirmDTO,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.FUNDRAISING))],
)
async def create_firm(
    dto: CreateInvestorFirmRequest, session: ManagedSession
) -> InvestorFirmDTO:
    created = await _svc(session).create_firm(
        name=dto.name,
        investor_type=dto.investor_type,
        website=dto.website,
        headquarters=dto.headquarters,
        description=dto.description,
    )
    return InvestorFirmDTO(**created.__dict__)


@router.get(
    "/people",
    response_model=InvestorPersonListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.FUNDRAISING))],
)
async def list_people(
    session: ManagedSession,
    firm_id: int | None = Query(default=None, ge=1),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> InvestorPersonListResponse:
    items, total = await _svc(session).list_people(
        firm_id=firm_id, search=search, limit=limit, cursor=cursor
    )
    next_cursor = items[-1].id if len(items) == limit else None
    return InvestorPersonListResponse(
        items=[InvestorPersonDTO(**p.__dict__) for p in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )


@router.post(
    "/people",
    response_model=InvestorPersonDTO,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.FUNDRAISING))],
)
async def create_person(
    dto: CreateInvestorPersonRequest, session: ManagedSession
) -> InvestorPersonDTO:
    created = await _svc(session).create_person(
        firm_id=dto.firm_id,
        full_name=dto.full_name,
        work_email=dto.work_email,
        title=dto.title,
        city=dto.city,
    )
    return InvestorPersonDTO(**created.__dict__)


@router.get(
    "/rounds",
    response_model=FundraisingRoundListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.FUNDRAISING))],
)
async def list_rounds(
    session: ManagedSession,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> FundraisingRoundListResponse:
    items, total = await _svc(session).list_rounds(limit=limit, cursor=cursor)
    next_cursor = items[-1].id if len(items) == limit else None
    return FundraisingRoundListResponse(
        items=[FundraisingRoundDTO(**r.__dict__) for r in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )
