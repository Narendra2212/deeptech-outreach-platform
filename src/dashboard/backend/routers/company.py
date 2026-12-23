"""The company profile: statements, how well each is supported, and their history."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field

from src.company.models import FactStatus
from src.company.profile import (
    CATALOGUE,
    current,
    history,
    load_profile,
    record_fact,
    withdraw_fact,
)
from src.config.settings import get_settings
from src.core.audit import json_safe
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Link, Text, out, refusals

router = APIRouter(prefix="/api/company", tags=["company"])

Key = Annotated[str, Field(min_length=1, max_length=60)]


class FactIn(In):
    value: Any
    status: FactStatus = FactStatus.UNVERIFIED
    evidence: Text | None = None
    source_url: Link | None = None
    as_of: date | None = None


class NamedFactIn(FactIn):
    key: Key


class ImportIn(In):
    facts: Annotated[list[NamedFactIn], Field(min_length=1, max_length=100)]


class WithdrawIn(In):
    reason: Annotated[str, Field(min_length=3, max_length=2000)]


async def _profile(session) -> dict[str, Any]:
    rows = {r.key: r for r in await current(session)}
    known = (await load_profile(session, get_settings())).facts
    items = []
    for key, (label, kind, group) in CATALOGUE.items():
        fact, row = known.get(key), rows.get(key)
        items.append(
            json_safe(
                {
                    "key": key,
                    "label": label,
                    "kind": kind,
                    "group": group,
                    "value": fact.value if fact else None,
                    "status": fact.status if fact else None,
                    "evidence": fact.evidence if fact else None,
                    "source_url": fact.source_url if fact else None,
                    "as_of": fact.as_of if fact else None,
                    "version": row.version if row else 0,
                    "recorded_by": row.recorded_by if row else None,
                    "recorded_at": row.recorded_at if row else None,
                    "verified_by": row.verified_by if row else None,
                }
            )
        )
    return {"items": items}


@router.get("/profile")
async def get_profile(session: Session):
    """Every statement, including those nobody has recorded yet."""
    return await _profile(session)


@router.put("/profile/{key}")
async def put_fact(key: str, payload: FactIn, session: Session, caller: Caller):
    """Record a new version of one statement."""
    async with refusals():
        fact = await record_fact(session, caller, key, **payload.model_dump())
        await session.commit()
    return out(fact)


@router.post("/profile/{key}/withdraw")
async def withdraw(key: str, payload: WithdrawIn, session: Session, caller: Caller):
    async with refusals():
        fact = await withdraw_fact(session, caller, key, payload.reason)
        await session.commit()
    return out(fact)


@router.get("/profile/{key}/history")
async def get_history(key: str, session: Session):
    return {"items": await history(session, key)}


@router.post("/profile-import")
async def import_facts(payload: ImportIn, session: Session, caller: Caller):
    """Record several statements at once: all of them, or none."""
    async with refusals():
        for fact in payload.facts:
            await record_fact(session, caller, **fact.model_dump())
        await session.commit()
    return await _profile(session)
