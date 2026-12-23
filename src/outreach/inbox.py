"""Bringing replies in from the mailbox.

Reads only conversations we started, and only when the owner has granted the
mailbox's read permission. What a reply says is data: it is classified by fixed
rules and shown to a person, never followed as an instruction.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import Settings
from src.database.models import InvestorPerson, InvestorTarget, OutreachMessage, SendLedger
from src.investors.outreach import InvestorOutreach
from src.outreach.people import SYSTEM
from src.outreach.sending import normalize_address
from src.sales.enums import ReplyClass
from src.sales.models import SalesContact, SalesLead
from src.sales.outreach import SalesOutreach
from src.utils.logging import get_logger

logger = get_logger(__name__)


async def sync_replies(
    session: AsyncSession, mailbox: Any, settings: Settings, *, days: int = 7
) -> dict[str, int]:
    """Record every new reply once, against the person we wrote to."""
    rows = await session.execute(
        select(SendLedger.thread_id, OutreachMessage)
        .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
        .where(SendLedger.thread_id.is_not(None))
        .order_by(SendLedger.id)
    )
    # The latest message in a conversation says what the reply is about.
    written = dict(rows.tuples().all())
    counts: Counter[str] = Counter()
    if not written:
        return dict(counts)
    for mail in await mailbox.replies(set(written), days=days):
        try:
            # One unreadable reply must not hold back the others.
            async with session.begin_nested():
                counts[await _take_in(session, mail, written[mail.thread_id], settings)] += 1
        except Exception as exc:  # noqa: BLE001 - reported, and retried next time
            logger.warning("Reply not recorded", mail=mail.id, error=type(exc).__name__)
            counts["failed"] += 1
    return dict(counts)


async def _take_in(session, mail, message: OutreachMessage, settings: Settings) -> str:
    if message.sales_contact_id:
        side = SalesOutreach(session, SYSTEM, settings)
        person = await session.get(SalesContact, message.sales_contact_id)
        about = await session.get(SalesLead, message.sales_lead_id or 0)
        links = {"lead_id": about.id if about else None}
    elif message.recipient_person_id:
        side = InvestorOutreach(session, SYSTEM, settings)
        person = await session.get(InvestorPerson, message.recipient_person_id)
        about = await session.get(InvestorTarget, message.target_id or 0)
        links = {"target_id": about.id if about else None}
    else:
        return "unknown"

    external_id = f"gmail:{mail.id}"
    if await session.scalar(
        select(side.activity.id).where(side.activity.external_id == external_id)
    ):
        return "known"
    kind = None
    if mail.is_from_mail_system:
        if "delay" in mail.subject.lower():
            return "delayed"
        kind = ReplyClass.BOUNCE
    elif mail.is_automatic:
        kind = ReplyClass.OUT_OF_OFFICE
    text = mail.text or mail.subject or "(empty)"
    if kind is None and normalize_address(mail.sender) != message.recipient_normalized:
        text = f"[From {mail.sender}]\n{text}"
    await side.log_reply(
        person,
        text,
        about=about,
        external_id=external_id,
        reply_class=kind,
        occurred_at=mail.received_at,
        **links,
    )
    return "recorded"
