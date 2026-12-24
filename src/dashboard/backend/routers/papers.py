"""Papers written ahead of time from the records. Each is shown to its own area."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import select

from src.config.settings import get_settings
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, Offset, out, page, refusals
from src.prepared import service
from src.prepared.models import PaperState, PreparedPaper
from src.prepared.writers import KINDS

router = APIRouter(prefix="/api/papers", tags=["papers"])


class PaperPatch(In):
    body: Annotated[str, Field(min_length=1, max_length=200_000)] | None = None
    state: Literal["new", "edited", "used", "dismissed"] | None = None


def paper_out(item: PreparedPaper, caller, *, full: bool = False):
    shown = out(item, label=KINDS[item.kind].label, may_change=caller.can(KINDS[item.kind].edits))
    return shown if full else {k: v for k, v in shown.items() if k != "body"}


@router.get("")
async def list_papers(
    session: Session,
    caller: Caller,
    kind: str | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    mine = [k for k in KINDS.values() if caller.can(k.needs)]
    query = select(PreparedPaper).where(PreparedPaper.kind.in_([k.key for k in mine]))
    if kind:
        query = query.where(PreparedPaper.kind == kind)
    order = [PreparedPaper.starts_on.desc(), PreparedPaper.kind, PreparedPaper.id]
    total, rows = await page(session, query, order, limit, offset)
    return {
        "total": total,
        "items": [paper_out(r, caller) for r in rows],
        "kinds": [{"key": k.key, "label": k.label, "what": k.what,
                   "may_prepare": caller.can(k.edits)} for k in mine],
    }  # fmt: skip


@router.post("/prepare/{kind}")
async def prepare_now(kind: str, session: Session, caller: Caller):
    """Read the records again. A paper somebody edited is left alone."""
    if kind not in KINDS or not caller.can(KINDS[kind].needs):
        raise HTTPException(status_code=404, detail=f"No paper {kind}")
    caller.require(KINDS[kind].edits)
    async with refusals():
        counts = await service.prepare(session, get_settings(), only=kind)
        await session.commit()
    return counts


@router.get("/{paper_id}")
async def get_paper(paper_id: int, session: Session, caller: Caller):
    async with refusals():
        return paper_out(await service.get(session, caller, paper_id), caller, full=True)


@router.patch("/{paper_id}")
async def change_paper(paper_id: int, payload: PaperPatch, session: Session, caller: Caller):
    async with refusals():
        item = await service.get(session, caller, paper_id, lock=True)
        values = payload.model_dump(exclude_none=True)
        if "state" in values:
            values["state"] = PaperState(values["state"])
        item = await service.change(session, caller, item, values)
        await session.commit()
    return paper_out(item, caller, full=True)
