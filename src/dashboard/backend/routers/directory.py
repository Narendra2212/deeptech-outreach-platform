"""The directory: everyone on both sides, with tags, own fields, lists and duplicates."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from pydantic import Field

from src.config.settings import get_settings
from src.crm.directory import KINDS, Directory
from src.crm.models import FieldType, RecordKind
from src.crm.relationships import contacts
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, Offset, as_download, out, refusals

router = APIRouter(prefix="/api/directory", tags=["directory"])

Tags = Annotated[list[str], Field(max_length=30)]
Asked = Annotated[str | None, Query(max_length=200)]
Picked = Annotated[list[str], Query(max_length=10)]


class TagsIn(In):
    tags: Tags


class ValuesIn(In):
    #: By field number. Null clears one.
    values: dict[int, Any]


class FieldIn(In):
    kind: RecordKind
    label: Annotated[str, Field(min_length=1, max_length=100)]
    type: FieldType
    options: Annotated[list[str], Field(max_length=50)] | None = None


class ShownIn(In):
    is_active: bool


class ListIn(In):
    kind: RecordKind
    name: Annotated[str, Field(min_length=1, max_length=100)]
    query: Annotated[str, Field(max_length=200)] | None = None
    tags: Tags = []


class PairIn(In):
    keep_id: int
    other_id: int


class EraseIn(In):
    reason: Annotated[str, Field(min_length=3, max_length=2000)]


class MergeIn(PairIn):
    reason: Annotated[str, Field(min_length=3, max_length=2000)]


@router.get("")
async def everyone(session: Session, caller: Caller, q: Asked = None):
    """People on both sides the caller may see, and whether an address is on both."""
    return {"items": await contacts(session, caller, q)}


@router.get("/kinds")
async def kinds(session: Session, caller: Caller):
    """The kinds of record the caller may see, with their own fields, tags and lists."""
    directory = Directory(session, caller)
    shown = []
    for kind, spec in KINDS.items():
        if caller.can(f"{spec.area}.read"):
            shown.append(
                {
                    "kind": kind,
                    "fields": [out(f) for f in await directory.fields(kind, hidden=True)],
                    "tags": [{"tag": t, "count": n} for t, n in await directory.tags(kind)],
                    "can_write": caller.can(f"{spec.area}.write"),
                    "can_merge": caller.can(f"{spec.area}.approve"),
                }
            )
    return {"items": shown, "lists": [out(row) for row in await directory.lists()]}


@router.post("/fields", status_code=201)
async def add_field(payload: FieldIn, session: Session, caller: Caller):
    async with refusals():
        field = await Directory(session, caller).add_field(
            payload.kind, payload.label, payload.type, payload.options
        )
        await session.commit()
    return out(field)


@router.patch("/fields/{field_id}")
async def show_field(field_id: int, payload: ShownIn, session: Session, caller: Caller):
    """Hide a field or show it again. What was written in it is kept."""
    async with refusals():
        field = await Directory(session, caller).show_field(field_id, payload.is_active)
        await session.commit()
    return out(field)


@router.post("/lists", status_code=201)
async def save_list(payload: ListIn, session: Session, caller: Caller):
    async with refusals():
        row = await Directory(session, caller).save_list(**payload.model_dump())
        await session.commit()
    return out(row)


@router.delete("/lists/{list_id}", status_code=204)
async def drop_list(list_id: int, session: Session, caller: Caller):
    async with refusals():
        await Directory(session, caller).drop_list(list_id)
        await session.commit()
    return Response(status_code=204)


@router.get("/{kind}")
async def find(
    kind: RecordKind,
    session: Session,
    caller: Caller,
    q: Asked = None,
    tag: Picked = [],  # noqa: B006 - FastAPI copies it
    limit: Limit = 100,
    offset: Offset = 0,
):
    total, items = await Directory(session, caller).find(kind, q, tag, limit=limit, offset=offset)
    return {"total": total, "items": items}


@router.post("/{kind}/export")
async def export(
    kind: RecordKind,
    session: Session,
    caller: Caller,
    q: Asked = None,
    tag: Picked = [],  # noqa: B006
):
    """The records found, as CSV. Who exported what is recorded."""
    content = await Directory(session, caller).export(kind, q, tag)
    await session.commit()
    return as_download(content, f"{kind.value}-{date.today()}.csv")


@router.get("/{kind}/duplicates")
async def duplicates(kind: RecordKind, session: Session, caller: Caller):
    return {"items": await Directory(session, caller).duplicates(kind)}


@router.post("/{kind}/separate", status_code=204)
async def separate(kind: RecordKind, payload: PairIn, session: Session, caller: Caller):
    """Say that two records only look alike, so they are not listed again."""
    async with refusals():
        await Directory(session, caller).keep_apart(kind, payload.keep_id, payload.other_id)
        await session.commit()
    return Response(status_code=204)


@router.post("/{kind}/merge")
async def merge(kind: RecordKind, payload: MergeIn, session: Session, caller: Caller):
    """Move everything to one record and remove the other. Cannot be undone."""
    async with refusals():
        row = await Directory(session, caller).merge(
            kind, payload.keep_id, payload.other_id, payload.reason
        )
        await session.commit()
        await session.refresh(row)
    return out(row)


@router.post("/{kind}/{record_id}/erase", status_code=204)
async def erase(
    kind: RecordKind, record_id: int, payload: EraseIn, session: Session, caller: Caller
):
    """Remove what is held about a person, and never write to them again. Cannot be undone."""
    async with refusals():
        await Directory(session, caller).erase(kind, record_id, payload.reason, get_settings())
        await session.commit()
    return Response(status_code=204)


@router.put("/{kind}/{record_id}/tags")
async def set_tags(
    kind: RecordKind, record_id: int, payload: TagsIn, session: Session, caller: Caller
):
    async with refusals():
        tags = await Directory(session, caller).set_tags(kind, record_id, payload.tags)
        await session.commit()
    return {"tags": tags}


@router.put("/{kind}/{record_id}/fields", status_code=204)
async def set_values(
    kind: RecordKind, record_id: int, payload: ValuesIn, session: Session, caller: Caller
):
    async with refusals():
        await Directory(session, caller).set_values(kind, record_id, payload.values)
        await session.commit()
    return Response(status_code=204)
