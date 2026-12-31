"""Thin FastAPI Router for Layered CRM API v2 (/api/v2/crm/*)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from src.dashboard.backend.deps import ManagedSession
from src.platform.modules.crm.repository import SqlAlchemyCrmRepository
from src.platform.modules.crm.schemas import (
    AccountDTO,
    AccountListResponse,
    ContactDTO,
    ContactListResponse,
    CreateAccountRequest,
    CreateContactRequest,
)
from src.platform.modules.crm.service import CrmService
from src.platform.security.policies import Action, Section, require_policy

router = APIRouter(prefix="/api/v2/crm", tags=["crm-v2"])


def _svc(session: ManagedSession) -> CrmService:
    return CrmService(SqlAlchemyCrmRepository(session))


@router.get(
    "/accounts",
    response_model=AccountListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CRM))],
)
async def list_accounts(
    session: ManagedSession,
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> AccountListResponse:
    items, total = await _svc(session).list_accounts(search=search, limit=limit, cursor=cursor)
    next_cursor = items[-1].id if len(items) == limit else None
    return AccountListResponse(
        items=[AccountDTO(**a.__dict__) for a in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )


@router.post(
    "/accounts",
    response_model=AccountDTO,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.CRM))],
)
async def create_account(dto: CreateAccountRequest, session: ManagedSession) -> AccountDTO:
    created = await _svc(session).create_account(
        name=dto.name,
        domain=dto.domain,
        industry=dto.industry,
        city=dto.city,
        country=dto.country,
    )
    return AccountDTO(**created.__dict__)


@router.get(
    "/contacts",
    response_model=ContactListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CRM))],
)
async def list_contacts(
    session: ManagedSession,
    account_id: int | None = Query(default=None, ge=1),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=1),
) -> ContactListResponse:
    items, total = await _svc(session).list_contacts(
        account_id=account_id, search=search, limit=limit, cursor=cursor
    )
    next_cursor = items[-1].id if len(items) == limit else None
    return ContactListResponse(
        items=[ContactDTO(**c.__dict__) for c in items],
        total=total,
        limit=limit,
        next_cursor=next_cursor,
    )


@router.post(
    "/contacts",
    response_model=ContactDTO,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.CRM))],
)
async def create_contact(dto: CreateContactRequest, session: ManagedSession) -> ContactDTO:
    created = await _svc(session).create_contact(
        account_id=dto.account_id,
        full_name=dto.full_name,
        email=dto.email,
        title=dto.title,
        phone=dto.phone,
    )
    return ContactDTO(**created.__dict__)
