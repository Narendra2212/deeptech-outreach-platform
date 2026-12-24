"""Teams, and who can access what."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field, StringConstraints

from src.core.access import Access, level
from src.core.models import User
from src.core.permissions import ALL_PERMISSIONS, MODULES
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Text, find, out, patch_of, refusals, sent

router = APIRouter(prefix="/api", tags=["access"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class _TeamIn(In):
    name: Name
    purpose: Text | None = None
    lead_id: int | None = None
    takes: list[str] = Field(default=[], max_length=len(MODULES))
    assigns_itself: bool = False


class TeamIn(_TeamIn):
    members: list[int] = Field(default=[], max_length=200)


class TeamPatch(patch_of(_TeamIn)):  # type: ignore[misc]
    is_active: bool | None = None


class AskIn(In):
    permission: str = Field(max_length=100)
    reason: Reason
    ends_on: date | None = None


class GiveIn(AskIn):
    user_id: int | None = None
    team_id: int | None = None


class AnswerIn(In):
    accept: bool
    ends_on: date | None = None
    reason: Reason | None = None


class ReasonIn(In):
    reason: Reason


class HandOverIn(In):
    to_id: int | None = None


def _team(item: Any, members: list[User]) -> dict[str, Any]:
    people = {u.id: u.full_name for u in members}
    return out(
        item,
        lead=people.get(item.lead_id),
        members=[{"id": u.id, "full_name": u.full_name, "job_title": u.job_title}
                 for u in members],
        access=sorted(g.permission for g in item.grants if g.is_live),
    )  # fmt: skip


async def _one(desk: Access, team_id: int) -> dict[str, Any]:
    return next(_team(t, m) for t, m in await desk.teams() if t.id == team_id)


@router.get("/teams")
async def list_teams(session: Session, caller: Caller):
    """Everyone signed in may see who works with whom."""
    return {"items": [_team(t, m) for t, m in await Access(session, caller).teams()],
            "areas": list(MODULES)}  # fmt: skip


@router.post("/teams", status_code=201)
async def add_team(payload: TeamIn, session: Session, caller: Caller):
    values = payload.model_dump()
    desk = Access(session, caller)
    async with refusals():
        item = await desk.add_team(values, values.pop("members"))
        await session.commit()
        return await _one(desk, item.id)


@router.patch("/teams/{team_id}")
async def change_team(team_id: int, payload: TeamPatch, session: Session, caller: Caller):
    desk = Access(session, caller)
    async with refusals():
        values = sent(payload, "name", "takes", "assigns_itself", "is_active")
        await desk.change_team(await desk.team(team_id), values)
        await session.commit()
        return await _one(desk, team_id)


@router.put("/teams/{team_id}/members/{user_id}")
async def add_member(team_id: int, user_id: int, session: Session, caller: Caller):
    desk = Access(session, caller)
    async with refusals():
        await desk.add_member(team_id, await find(session, User, user_id))
        await session.commit()
        return await _one(desk, team_id)


@router.delete("/teams/{team_id}/members/{user_id}", status_code=204)
async def drop_member(team_id: int, user_id: int, session: Session, caller: Caller) -> None:
    async with refusals():
        await Access(session, caller).drop_member(team_id, user_id)
        await session.commit()


@router.get("/access/mine")
async def my_access(caller: Caller):
    """What the caller can open, and what they could ask for."""
    return {
        "modules": {m: level(caller.permissions, m) for m in MODULES},
        "could_ask": sorted(ALL_PERMISSIONS - caller.permissions),
    }


@router.get("/access/matrix")
async def show_matrix(session: Session, caller: Caller):
    caller.require("admin.read")
    return await Access(session, caller).matrix()


@router.get("/access/grants")
async def list_grants(session: Session, caller: Caller):
    caller.require("admin.read")
    return {"items": [out(g) for g in await Access(session, caller).grants()]}


@router.post("/access/requests", status_code=201)
async def ask_for_access(payload: AskIn, session: Session, caller: Caller):
    async with refusals():
        item = await Access(session, caller).ask(**payload.model_dump())
        await session.commit()
        return out(item)


@router.post("/access/grants", status_code=201)
async def give_access(payload: GiveIn, session: Session, caller: Caller):
    async with refusals():
        item = await Access(session, caller).give(**payload.model_dump())
        await session.commit()
        return out(item)


@router.post("/access/grants/{grant_id}/answer")
async def answer_request(grant_id: int, payload: AnswerIn, session: Session, caller: Caller):
    desk = Access(session, caller)
    async with refusals():
        item = await desk.answer(await desk.grant(grant_id), **payload.model_dump())
        await session.commit()
        return out(item)


@router.post("/access/grants/{grant_id}/end")
async def end_access(grant_id: int, payload: ReasonIn, session: Session, caller: Caller):
    desk = Access(session, caller)
    async with refusals():
        item = await desk.end(await desk.grant(grant_id), payload.reason)
        await session.commit()
        return out(item)


@router.post("/access/people/{user_id}/hand-over")
async def hand_over(user_id: int, payload: HandOverIn, session: Session, caller: Caller):
    """Move somebody's open tasks, before or after they leave."""
    async with refusals():
        counts = await Access(session, caller).hand_over(
            await find(session, User, user_id), payload.to_id
        )
        await session.commit()
        return counts
