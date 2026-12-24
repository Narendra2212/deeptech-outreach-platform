"""Company documents API: contracts, NDAs, IP and company papers."""

import asyncio
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import or_, select

from src.compliance.service import today
from src.core.audit import json_safe
from src.core.models import User
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Offset,
    Text,
    approval_of,
    as_download,
    out,
    page,
    patch_of,
    read_upload,
    refusals,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.documents.models import CompanyDocument, DocumentAccess, DocumentKind, DocumentState
from src.documents.service import Documents, dates, may_change, may_manage, near, seen_by
from src.utils.reading import paper_dates, pdf_text

router = APIRouter(prefix="/api/documents", tags=["documents"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class _DocumentIn(In):
    title: Name
    kind: DocumentKind
    access: DocumentAccess = DocumentAccess.CONFIDENTIAL
    party: Name | None = None
    reference: Name | None = None
    summary: Text | None = None
    owner_id: int | None = None
    project_id: int | None = None
    signed_on: date | None = None
    starts_on: date | None = None
    expires_on: date | None = None
    notice_by: date | None = None
    renews_itself: bool = False
    remind_days: Annotated[int, Field(ge=1, le=365)] = 30


class DocumentIn(_DocumentIn):
    #: Already signed or issued. A draft goes through approval instead.
    in_force: bool = False


DocumentPatch = patch_of(_DocumentIn, "signed_on")


class ReaderIn(In):
    user_id: int
    can_change: bool = False


class ReadersIn(In):
    readers: Annotated[list[ReaderIn], Field(max_length=100)]


class ReasonIn(In):
    reason: Reason


class CopyIn(In):
    version: int
    category: Annotated[str, Field(min_length=1, max_length=100)]


def document_row(item: CompanyDocument, caller) -> dict[str, Any]:
    """The record without its files. The columns of ``versions`` skip the contents."""
    coming = [
        {"what": what, "on": day, "near": near(item, day), "passed": day < today()}
        for _, day, what in dates(item)
    ]
    return out(
        item,
        dates=json_safe(coming),
        latest=item.versions[-1].number if item.versions else None,
        can_change=may_change(caller, item),
        can_manage=may_manage(caller, item),
    )


async def _document(session, caller, item: CompanyDocument) -> dict[str, Any]:
    ids = {item.owner_id, *(r.user_id for r in item.readers)}
    names = dict(
        (await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()
    )
    fields = ("number", "note", "is_signed", "filename", "size", "sha256", "added_by", "added_at",
              "removed_reason")  # fmt: skip
    return document_row(item, caller) | {
        "owner": names.get(item.owner_id),
        "versions": [json_safe({f: getattr(v, f) for f in fields}) for v in item.versions[::-1]],
        "approval": await approval_of(session, "company_document", item.id),
        "readers": [
            {"user_id": r.user_id, "name": names.get(r.user_id), "can_change": r.can_change}
            for r in item.readers
        ],
    }


@router.get("")
async def list_documents(
    session: Session,
    caller: Caller,
    kind: DocumentKind | None = None,
    state: DocumentState | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    """The documents the caller may see. The others are not counted either."""
    query = select(CompanyDocument).where(*seen_by(caller))
    if kind:
        query = query.where(CompanyDocument.kind == kind)
    if state:
        query = query.where(CompanyDocument.state == state)
    if q:
        columns = (CompanyDocument.title, CompanyDocument.party, CompanyDocument.reference)
        query = query.where(or_(*(c.icontains(q, autoescape=True) for c in columns)))
    order = [CompanyDocument.expires_on.asc().nulls_last(), CompanyDocument.title]
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [document_row(d, caller) for d in rows]}


@router.post("", status_code=201)
async def add_document(payload: DocumentIn, session: Session, caller: Caller):
    values = payload.model_dump()
    in_force = values.pop("in_force")
    async with refusals():
        item = await Documents(session, caller).add(values, in_force=in_force)
        await session.commit()
        return await _document(session, caller, item)


@router.get("/{document_id}")
async def get_document(document_id: int, session: Session, caller: Caller):
    async with refusals():
        item = await Documents(session, caller).get(document_id)
        return await _document(session, caller, item)


@router.patch("/{document_id}")
async def change_document(
    document_id: int, payload: DocumentPatch, session: Session, caller: Caller  # type: ignore
):
    needed = ("title", "kind", "access", "owner_id", "renews_itself", "remind_days")
    async with refusals():
        desk = Documents(session, caller)
        item = await desk.change(await desk.get(document_id), sent(payload, *needed))
        await session.commit()
        return await _document(session, caller, item)


@router.put("/{document_id}/readers")
async def set_readers(document_id: int, payload: ReadersIn, session: Session, caller: Caller):
    """Who may see a confidential document, beside its owner and the founders."""
    async with refusals():
        desk = Documents(session, caller)
        readers = [(r.user_id, r.can_change) for r in payload.readers]
        item = await desk.set_readers(await desk.get(document_id), readers)
        await session.commit()
        return await _document(session, caller, item)


@router.post("/{document_id}/versions", status_code=201)
async def add_version(
    document_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(min_length=1, max_length=300)],
    note: Annotated[str, Query(min_length=1, max_length=2000)],
):
    """Add a version. The request body is the file. Earlier versions stay."""
    content, name = await read_upload(request, filename)
    async with refusals():
        desk = Documents(session, caller)
        item = await desk.add_version(
            await desk.get(document_id), filename=name, content=content, note=note
        )
        await session.commit()
        return await _document(session, caller, item)


@router.get("/{document_id}/versions/{number}")
async def open_version(document_id: int, number: int, session: Session, caller: Caller):
    async with refusals():
        desk = Documents(session, caller)
        version = await desk.open(await desk.get(document_id), number)
        content, name = version.content, version.filename
        await session.commit()
    return as_download(content, name)


@router.get("/{document_id}/versions/{number}/dates")
async def read_dates(document_id: int, number: int, session: Session, caller: Caller):
    """Dates a PDF seems to give, with the words around them. Nothing is saved."""
    async with refusals():
        desk = Documents(session, caller)
        version = await desk.open(await desk.get(document_id), number)
        text = await asyncio.to_thread(pdf_text, version.content)
        await session.commit()
    return json_safe({"found": await asyncio.to_thread(paper_dates, text)})


@router.post("/{document_id}/versions/{number}/remove")
async def remove_file(
    document_id: int, number: int, payload: ReasonIn, session: Session, caller: Caller
):
    async with refusals():
        desk = Documents(session, caller)
        item = await desk.remove_file(await desk.get(document_id), number, payload.reason)
        await session.commit()
        return await _document(session, caller, item)


@router.post("/{document_id}/request-approval")
async def request_signature(document_id: int, session: Session, caller: Caller):
    """Ask a founder to agree to the latest text before it is signed."""
    async with refusals():
        desk = Documents(session, caller)
        request = await desk.request_signature(await desk.get(document_id))
        await session.commit()
    return approval_out(request, caller)


@router.post("/{document_id}/signed", status_code=201)
async def signed(
    document_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(min_length=1, max_length=300)],
    signed_on: date,
):
    """File the signed copy of an approved text. The request body is the file."""
    content, name = await read_upload(request, filename)
    async with refusals():
        desk = Documents(session, caller)
        item = await desk.signed(
            await desk.get(document_id), signed_on=signed_on, filename=name, content=content
        )
        await session.commit()
        return await _document(session, caller, item)


@router.post("/{document_id}/end")
async def end(document_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        desk = Documents(session, caller)
        item = await desk.end(await desk.get(document_id), payload.reason)
        await session.commit()
        return await _document(session, caller, item)


@router.post("/{document_id}/data-room", status_code=201)
async def to_data_room(document_id: int, payload: CopyIn, session: Session, caller: Caller):
    """Copy one version to the data room. It stays internal until cleared there."""
    async with refusals():
        desk = Documents(session, caller)
        copy = await desk.to_data_room(
            await desk.get(document_id), payload.version, payload.category
        )
        await session.commit()
        return {"id": copy.id, "title": copy.title, "access": copy.access}


@router.get("/{document_id}/history")
async def history(document_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = Documents(session, caller)
        events = await desk.history(await desk.get(document_id))
    return {"items": [out(e) for e in events]}
