"""Rules of the company's papers.

A confidential document does not exist for somebody who may not see it: it is
absent from lists, searches, reports and refusals alike. Its title stays out of
the audit log and out of tasks, which other people can read.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from src.compliance.service import MAX_FILE, end_of, today
from src.core.approvals import ApprovalService
from src.core.audit import apply_changes, record
from src.core.enums import WorkState
from src.core.identity import Principal
from src.core.models import ApprovalRequest, AuditEvent, User
from src.core.permissions import permissions_for
from src.core.work import follow, notify_permission
from src.database.types import utcnow
from src.documents.models import (
    CompanyDocument,
    DocumentAccess,
    DocumentReader,
    DocumentState,
    DocumentVersion,
)
from src.investors.dataroom import DataRoom
from src.investors.models import DataRoomFile
from src.projects.models import Project

SIGN = "document.sign"
SUBJECT = "company_document"


class DocumentError(ValueError):
    """A document rule said no. The message is shown to the user."""


def sees_all(by: Principal) -> bool:
    # The shared key proves nobody's identity, so it opens nothing confidential.
    return by.verified and by.can("documents.approve")


def seen_by(by: Principal) -> list[Any]:
    """Conditions on the documents this person may know about."""
    if sees_all(by):
        return []
    rules = [CompanyDocument.access == DocumentAccess.COMPANY]
    if by.user_id:
        rules += [
            CompanyDocument.owner_id == by.user_id,
            CompanyDocument.readers.any(DocumentReader.user_id == by.user_id),
        ]
    return [or_(*rules)]


def may_manage(by: Principal, item: CompanyDocument) -> bool:
    """Decide who else sees it: its owner and the founders."""
    return by.can("documents.write") and (
        sees_all(by) or (by.user_id is not None and item.owner_id == by.user_id)
    )


def may_change(by: Principal, item: CompanyDocument) -> bool:
    if may_manage(by, item):
        return True
    return by.can("documents.write") and (
        item.access == DocumentAccess.COMPANY
        or any(r.user_id == by.user_id and r.can_change for r in item.readers)
    )


def dates(item: CompanyDocument) -> list[tuple[str, date, str]]:
    """The dates somebody has to act on: (key, day, what it means)."""
    if item.state != DocumentState.IN_FORCE:
        return []
    found = []
    if item.notice_by:
        choice = "cancel, or it renews itself" if item.renews_itself else "renew or let it run out"
        found.append(("notice", item.notice_by, f"Last day to {choice}"))
    if item.expires_on:
        found.append(
            ("expiry", item.expires_on, "Renews itself" if item.renews_itself else "Runs out")
        )
    return found


def near(item: CompanyDocument, day: date) -> bool:
    return day <= today() + timedelta(days=item.remind_days)


class Documents:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    def _log(self, item: Any, action: str, changes: dict | None = None, reason: str | None = None):
        record(self.session, self.by, f"document.{action}", SUBJECT, item.id, changes, reason)

    async def _saved(self, item: CompanyDocument) -> CompanyDocument:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def get(self, document_id: int) -> CompanyDocument:
        item = await self.session.scalar(
            select(CompanyDocument).where(CompanyDocument.id == document_id, *seen_by(self.by))
        )
        if item is None:
            # The same words whether it is hidden or was never there.
            raise LookupError(f"No document {document_id}")
        return item

    def _writable(self, item: CompanyDocument) -> None:
        if not may_change(self.by, item):
            raise DocumentError("You may read this document, not change it")
        if item.state == DocumentState.ENDED:
            raise DocumentError("This document has ended")

    async def _reader(self, user_id: int) -> User:
        user = await self.session.get(User, user_id)
        if user is None or not user.is_active:
            raise DocumentError("Choose someone with an active account")
        if "documents.read" not in permissions_for(user.role_names):
            raise DocumentError(f"{user.full_name}'s role does not include company documents")
        return user

    async def _check(self, values: dict[str, Any], item: CompanyDocument | None = None) -> None:
        def now(name: str) -> Any:
            return values.get(name, getattr(item, name) if item else None)

        if values.get("owner_id"):
            await self._reader(values["owner_id"])
        project_id = values.get("project_id")
        if project_id and await self.session.get(Project, project_id) is None:
            raise DocumentError("Choose a project that exists")
        start, end, notice = now("starts_on"), now("expires_on"), now("notice_by")
        if start and end and end < start:
            raise DocumentError("It cannot run out before it starts")
        if notice and end and notice > end:
            raise DocumentError("The last day to give notice comes before it runs out")
        if now("renews_itself") and not end:
            raise DocumentError("Give the date it renews on")

    # -- the record ------------------------------------------------------------------

    async def add(self, values: dict[str, Any], *, in_force: bool) -> CompanyDocument:
        """File a document. ``in_force`` records one that already applies."""
        values = dict(values)
        owner = values.get("owner_id") or self.by.user_id
        if owner is None:
            raise DocumentError("Choose who looks after it")
        values["owner_id"] = owner
        await self._check(values)
        if values.get("signed_on") and values["signed_on"] > today():
            raise DocumentError("That date is in the future")
        if values.get("signed_on") and not in_force:
            raise DocumentError("A signed document is not a draft")
        item = CompanyDocument(
            created_by=self.by.name,
            state=DocumentState.IN_FORCE if in_force else DocumentState.DRAFT,
            versions=[],
            readers=[],
            **values,
        )
        self.session.add(item)
        await self.session.flush()
        if self.by.user_id and owner != self.by.user_id:
            # Whoever files it for somebody else can still finish the job.
            item.readers.append(DocumentReader(user_id=self.by.user_id, can_change=True))
        self._log(item, "added", {"kind": {"to": item.kind}, "state": {"to": item.state}})
        await self._saved(item)
        await self.sync(item)
        return item

    async def change(self, item: CompanyDocument, values: dict[str, Any]) -> CompanyDocument:
        self._writable(item)
        moved = {k for k, v in values.items() if getattr(item, k) != v}
        if moved & {"owner_id", "access"} and not may_manage(self.by, item):
            raise DocumentError("Only its owner or a founder decides who sees it")
        await self._check(values, item)
        if changes := apply_changes(item, values):
            await self._withdraw(item)
            # Names of fields only: this log is read by people who may not see it.
            self._log(item, "changed", {"fields": {"to": sorted(changes)}})
        await self._saved(item)
        await self.sync(item)
        return item

    async def set_readers(
        self, item: CompanyDocument, readers: Iterable[tuple[int, bool]]
    ) -> CompanyDocument:
        if not may_manage(self.by, item):
            raise DocumentError("Only its owner or a founder decides who sees it")
        wanted = dict(readers)
        for user_id in wanted:
            await self._reader(user_id)
        before = {r.user_id: r.can_change for r in item.readers}
        held = {r.user_id: r for r in item.readers}
        for user_id, reader in held.items():
            if user_id not in wanted:
                item.readers.remove(reader)
            else:
                reader.can_change = wanted[user_id]
        for user_id in sorted(wanted.keys() - held.keys()):
            item.readers.append(DocumentReader(user_id=user_id, can_change=wanted[user_id]))
        if wanted != before:
            self._log(item, "readers_changed", {"readers": {"from": before, "to": wanted}})
        return await self._saved(item)

    async def end(self, item: CompanyDocument, reason: str) -> CompanyDocument:
        self._writable(item)
        await self._withdraw(item)
        item.state, item.ended_reason = DocumentState.ENDED, reason
        self._log(item, "ended")
        await self._saved(item)
        await self.sync(item)
        return item

    # -- versions ----------------------------------------------------------------------

    def _store(
        self, item: CompanyDocument, filename: str, content: bytes, note: str, signed: bool
    ) -> None:
        if not content:
            raise DocumentError("The file is empty")
        if len(content) > MAX_FILE:
            raise DocumentError(f"Files can be up to {MAX_FILE // 1024 // 1024} MB")
        digest = hashlib.sha256(content).hexdigest()
        latest = item.versions[-1] if item.versions else None
        if latest and latest.sha256 == digest and latest.is_signed == signed:
            raise DocumentError("This is the same file as the latest version")
        version = DocumentVersion(
            document_id=item.id,
            number=(latest.number if latest else 0) + 1,
            note=note,
            is_signed=signed,
            filename=filename,
            size=len(content),
            sha256=digest,
            content=content,
            added_by=self.by.name,
            added_at=utcnow(),
        )
        self.session.add(version)
        self._log(item, "version_added", {"version": {"to": version.number},
                                          "sha256": {"to": digest}})  # fmt: skip

    async def add_version(
        self, item: CompanyDocument, *, filename: str, content: bytes, note: str
    ) -> CompanyDocument:
        self._writable(item)
        await self._withdraw(item)
        self._store(item, filename, content, note, signed=False)
        return await self._saved(item)

    async def open(self, item: CompanyDocument, number: int) -> DocumentVersion:
        """Read a file. Every reading is recorded."""
        version = await self.session.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == item.id, DocumentVersion.number == number)
            .options(undefer(DocumentVersion.content))
            .execution_options(populate_existing=True)
        )
        if version is None:
            raise LookupError(f"No version {number} of this document")
        if version.content is None:
            raise DocumentError("This file was removed")
        self._log(item, "opened", {"version": {"to": number}})
        return version

    async def remove_file(self, item: CompanyDocument, number: int, reason: str) -> CompanyDocument:
        """Empty a file that should never have been stored. The record of it stays."""
        if not sees_all(self.by):
            raise DocumentError("Only a founder can remove a stored file")
        version = next((v for v in item.versions if v.number == number), None)
        if version is None:
            raise LookupError(f"No version {number} of this document")
        if version.removed_reason:
            raise DocumentError("This file was removed already")
        await self._withdraw(item)
        version.content, version.removed_reason = None, reason
        self._log(item, "file_removed", {"version": {"from": number}})
        return await self._saved(item)

    # -- signing -------------------------------------------------------------------------

    def _content(self, item: CompanyDocument) -> dict[str, Any]:
        latest = item.versions[-1]
        fields = ("title", "kind", "party", "starts_on", "expires_on", "notice_by", "renews_itself")
        return {f: getattr(item, f) for f in fields} | {
            "version": latest.number,
            "sha256": latest.sha256,
        }

    async def _withdraw(self, item: CompanyDocument) -> None:
        await ApprovalService(self.session).withdraw(
            action=SIGN, subject_type=SUBJECT, subject_id=item.id
        )

    async def request_signature(self, item: CompanyDocument) -> ApprovalRequest:
        """Ask a founder to agree to exactly this text before anyone signs it."""
        self._writable(item)
        if item.state != DocumentState.DRAFT:
            raise DocumentError("Only a draft needs approval to be signed")
        if not item.versions or item.versions[-1].removed_reason:
            raise DocumentError("Add the text to be signed first")
        party = f" with {item.party}" if item.party else ""
        request = await ApprovalService(self.session).request(
            action=SIGN,
            permission="documents.approve",
            subject_type=SUBJECT,
            subject_id=item.id,
            content=self._content(item),
            summary=f"Sign “{item.title}”{party}, version {item.versions[-1].number}",
            by=self.by,
        )
        self._log(item, "submitted", {"version": {"to": item.versions[-1].number}})
        return request

    async def signed(
        self, item: CompanyDocument, *, signed_on: date, filename: str, content: bytes
    ) -> CompanyDocument:
        """File the signed copy of an approved text. People sign it, not the platform."""
        self._writable(item)
        if item.state != DocumentState.DRAFT:
            raise DocumentError("It is in force already. Add a new version instead.")
        if signed_on > today():
            raise DocumentError("That date is in the future")
        if not item.versions:
            raise DocumentError("Add the text to be signed first")
        await ApprovalService(self.session).consume(
            action=SIGN, subject_type=SUBJECT, subject_id=item.id, content=self._content(item)
        )
        self._store(item, filename, content, f"Signed copy of version {item.versions[-1].number}",
                    signed=True)  # fmt: skip
        item.state, item.signed_on = DocumentState.IN_FORCE, signed_on
        self._log(item, "signed", {"on": {"to": signed_on}})
        await self._saved(item)
        await self.sync(item)
        return item

    # -- leaving the register ---------------------------------------------------------------

    async def to_data_room(self, item: CompanyDocument, number: int, category: str) -> DataRoomFile:
        """Copy one version to the data room, where it is still internal.

        Clearing it for investors, and each link to it, need approval there.
        """
        self.by.require("fundraising.write")
        if not sees_all(self.by):
            raise DocumentError("Only a founder can put a company document in the data room")
        version = await self.open(item, number)
        copy = await DataRoom(self.session, self.by).add(
            title=item.title,
            category=category,
            filename=version.filename,
            content=version.content,
        )
        self._log(item, "copied_to_data_room", {"version": {"to": number},
                                                "file": {"to": copy.id}})  # fmt: skip
        return copy

    async def history(self, item: CompanyDocument) -> list[AuditEvent]:
        """Who did what with it, and who opened it."""
        if not may_manage(self.by, item):
            raise DocumentError("Only its owner or a founder sees who opened it")
        rows = await self.session.scalars(
            select(AuditEvent)
            .where(AuditEvent.entity_type == SUBJECT, AuditEvent.entity_id == str(item.id))
            .order_by(AuditEvent.id.desc())
            .limit(200)
        )
        return list(rows)

    # -- reminders -----------------------------------------------------------------------------

    async def sync(self, item: CompanyDocument) -> None:
        """Make the owner's tasks agree with the dates."""
        wanted = {key: (day, what) for key, day, what in dates(item) if near(item, day)}
        secret = item.access == DocumentAccess.CONFIDENTIAL
        name = f"Confidential document {item.id}" if secret else item.title
        for key in ("notice", "expiry"):
            day, what = wanted.get(key, (None, ""))
            ended = None
            if day is None:
                over = item.state == DocumentState.ENDED
                ended = WorkState.CANCELLED if over else WorkState.COMPLETED
            await follow(
                self.session,
                f"document:{item.id}:{key}",
                by=self.by,
                ended=ended,
                evidence="The document's dates were changed",
                kind="document",
                subject=(SUBJECT, item.id),
                description="Closes by itself when the document is renewed, changed or ended.",
                **(
                    {}
                    if day is None
                    else {
                        "title": f"{name}: {what[0].lower()}{what[1:]}, {day}"[:500],
                        "assignee_id": item.owner_id,
                        "due_at": end_of(day),
                    }
                ),
            )


async def sweep(session: AsyncSession) -> dict[str, int]:
    """Raise the tasks for dates coming up. Safe to run any number of times.

    A date that passed, or whose owner has left, is brought to the founders.
    """
    service = Documents(session, Principal(name="document-reminders"))
    counts = {"documents": 0, "escalated": 0}
    items = await session.scalars(
        select(CompanyDocument).where(
            CompanyDocument.state == DocumentState.IN_FORCE,
            or_(CompanyDocument.expires_on.is_not(None), CompanyDocument.notice_by.is_not(None)),
        )
    )
    for item in items.all():
        coming = [d for d in dates(item) if near(item, d[1])]
        if not coming:
            continue
        counts["documents"] += 1
        await service.sync(item)
        owner = await session.get(User, item.owner_id)
        for key, day, what in coming:
            passed = day < today() and not (key == "expiry" and item.renews_itself)
            if passed or not owner.is_active:
                why = "" if owner.is_active else " Its owner has left."
                counts["escalated"] += await notify_permission(
                    session,
                    "documents.approve",
                    kind="document",
                    message=f"{item.title}: {what.lower()}, {day}.{why}",
                    link=f"#/documents/{item.id}",
                    dedupe_key=f"document:{item.id}:{key}:{day}:{'late' if passed else 'owner'}",
                )
    return counts


async def coming_up(
    session: AsyncSession, by: Principal | None, until: date
) -> list[tuple[CompanyDocument, date, str]]:
    """Dates to act on, soonest first. With no person, company-wide papers only."""
    rule = [CompanyDocument.access == DocumentAccess.COMPANY] if by is None else seen_by(by)
    items = await session.scalars(
        select(CompanyDocument).where(CompanyDocument.state == DocumentState.IN_FORCE, *rule)
    )
    found = [(d, day, what) for d in items for _, day, what in dates(d) if day <= until]
    return sorted(found, key=lambda f: (f[1], f[0].id))
