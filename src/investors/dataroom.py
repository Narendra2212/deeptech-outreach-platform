"""The data room: documents shown to named investors for a limited time.

Two people are involved in every disclosure. Someone with approval rights clears
a file for investors, and a second person approves each link before it works.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from src.compliance.service import MAX_FILE
from src.core.approvals import ApprovalService
from src.core.audit import record
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.database.models import InvestorTarget
from src.database.types import utcnow
from src.investors.desk import InvestorError
from src.investors.models import (
    DataRoomFile,
    DataRoomLink,
    DataRoomLinkFile,
    DataRoomView,
    FileAccess,
)
from src.outreach.people import SYSTEM

SHARE = "data_room.share"
MAX_DAYS = 90


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class DataRoom:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    async def add(
        self, *, title: str, category: str, filename: str, content: bytes
    ) -> DataRoomFile:
        if not content:
            raise InvestorError("The file is empty")
        if len(content) > MAX_FILE:
            raise InvestorError(f"Files can be up to {MAX_FILE // 1024 // 1024} MB")
        item = DataRoomFile(
            title=title,
            category=category,
            filename=filename,
            content=content,
            size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            uploaded_by=self.by.name,
        )
        self.session.add(item)
        await self.session.flush()
        record(self.session, self.by, "data_room.added", "data_room_file", item.id)
        return item

    async def clear(self, item: DataRoomFile, access: FileAccess) -> DataRoomFile:
        """Decide whether a file may be shown to investors at all."""
        self.by.require("fundraising.approve")
        if not self.by.verified:
            raise InvestorError("Clearing a file needs a personal account; sign in as yourself")
        if item.withdrawn_at:
            raise InvestorError("This file has been withdrawn")
        before, item.access = item.access, access
        item.cleared_by = self.by.name if access == FileAccess.INVESTORS else None
        await self.session.flush()
        record(
            self.session,
            self.by,
            "data_room.cleared",
            "data_room_file",
            item.id,
            {"access": {"from": before, "to": access}},
        )
        return item

    async def withdraw(self, item: DataRoomFile, reason: str) -> DataRoomFile:
        item.withdrawn_at = item.withdrawn_at or utcnow()
        await self.session.flush()
        record(
            self.session,
            self.by,
            "data_room.withdrawn",
            "data_room_file",
            item.id,
            reason=reason,
        )
        return item

    # -- sharing ------------------------------------------------------------

    async def files_of(self, link: DataRoomLink) -> list[DataRoomFile]:
        rows = await self.session.scalars(
            select(DataRoomFile)
            .join(DataRoomLinkFile, DataRoomLinkFile.file_id == DataRoomFile.id)
            .where(DataRoomLinkFile.link_id == link.id)
            .order_by(DataRoomFile.category, DataRoomFile.title)
        )
        return list(rows)

    async def _content(self, link: DataRoomLink) -> dict[str, Any]:
        return {
            "target": link.target_id,
            "recipient": link.recipient,
            "valid_days": link.valid_days,
            "files": [[f.id, f.sha256] for f in await self.files_of(link)],
        }

    async def propose(
        self, target: InvestorTarget, recipient: str, file_ids: list[int], valid_days: int
    ) -> tuple[DataRoomLink, ApprovalRequest]:
        if not 1 <= valid_days <= MAX_DAYS:
            raise InvestorError(f"A link can last 1 to {MAX_DAYS} days")
        files = list(
            await self.session.scalars(select(DataRoomFile).where(DataRoomFile.id.in_(file_ids)))
        )
        if not files or len(files) != len(set(file_ids)):
            raise InvestorError("Choose files that exist")
        for item in files:
            self._check_shareable(item)
        link = DataRoomLink(
            target_id=target.id,
            recipient=recipient,
            valid_days=valid_days,
            requested_by=self.by.name,
        )
        self.session.add(link)
        await self.session.flush()
        self.session.add_all(DataRoomLinkFile(link_id=link.id, file_id=f.id) for f in files)
        await self.session.flush()
        request = await ApprovalService(self.session).request(
            action=SHARE,
            permission="fundraising.approve",
            subject_type="data_room_link",
            subject_id=link.id,
            content=await self._content(link),
            summary=f"Show {len(files)} files to {recipient} for {valid_days} days: "
            + ", ".join(sorted(f.title for f in files)),
            by=self.by,
        )
        return link, request

    @staticmethod
    def _check_shareable(item: DataRoomFile) -> None:
        if item.withdrawn_at:
            raise InvestorError(f"{item.title} has been withdrawn")
        if item.access != FileAccess.INVESTORS:
            raise InvestorError(f"{item.title} is internal. An approver must clear it first.")

    async def issue(self, link: DataRoomLink) -> str:
        """Make an approved link work. The secret part is returned once, here."""
        if link.issued_at:
            raise InvestorError("This link has already been made. Ask for a new one if it is lost.")
        for item in await self.files_of(link):
            self._check_shareable(item)
        await ApprovalService(self.session).consume(
            action=SHARE,
            subject_type="data_room_link",
            subject_id=link.id,
            content=await self._content(link),
        )
        token = secrets.token_urlsafe(32)
        link.token_sha256 = _hash(token)
        link.issued_at = utcnow()
        link.expires_at = link.issued_at + timedelta(days=link.valid_days)
        await self.session.flush()
        record(self.session, self.by, "data_room.shared", "data_room_link", link.id)
        return token

    async def revoke(self, link: DataRoomLink) -> DataRoomLink:
        link.revoked_at = link.revoked_at or utcnow()
        await self.session.flush()
        record(self.session, self.by, "data_room.revoked", "data_room_link", link.id)
        return link


async def open_link(session: AsyncSession, token: str) -> DataRoomLink | None:
    """The link for a token, if it works right now."""
    link = await session.scalar(
        select(DataRoomLink).where(DataRoomLink.token_sha256 == _hash(token))
    )
    if link is None or link.revoked_at or link.expires_at <= utcnow():
        return None
    return link


async def open_file(session: AsyncSession, link: DataRoomLink, file_id: int) -> DataRoomFile | None:
    """A file through a link: only one on that link, and still cleared."""
    return await session.scalar(
        select(DataRoomFile)
        .join(DataRoomLinkFile, DataRoomLinkFile.file_id == DataRoomFile.id)
        .where(
            DataRoomLinkFile.link_id == link.id,
            DataRoomFile.id == file_id,
            DataRoomFile.access == FileAccess.INVESTORS,
            DataRoomFile.withdrawn_at.is_(None),
        )
        .options(undefer(DataRoomFile.content))
    )


async def visible_files(session: AsyncSession, link: DataRoomLink) -> list[DataRoomFile]:
    files = await DataRoom(session, SYSTEM).files_of(link)
    return [f for f in files if f.access == FileAccess.INVESTORS and not f.withdrawn_at]


def log_view(session: AsyncSession, link: DataRoomLink, file_id: int | None = None) -> None:
    session.add(DataRoomView(link_id=link.id, file_id=file_id))
