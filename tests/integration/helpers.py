"""Shared steps and a stand-in mailbox. Nothing here reaches a real service."""

from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import select

from src.compliance.service import today
from src.config.constants import DispatchStatus
from src.database.models import SendLedger
from src.database.types import utcnow
from src.integrations.gmail import InboundMail, OutreachDispatcher
from src.integrations.gmail.client import SendReceipt
from src.investors.outreach import sync_sent as sync_investors
from src.outreach.campaigns import run_due
from src.outreach.inbox import sync_replies
from src.sales.outreach import sync_sent as sync_customers
from src.utils.site import parse_page

SOURCE = {"source_url": "https://example.com/contact"}
TODAY = str(today())
#: A Wednesday, 11:30 in India.
WORKDAY = datetime(2027, 1, 6, 6, 0, tzinfo=UTC)


async def ok(response):
    reply = await response
    assert reply.status_code < 300, reply.text
    return reply.json() if reply.content else None


async def refused(response, words, status=409):
    reply = await response
    assert reply.status_code == status, reply.text
    assert words in reply.text, reply.text


async def approve(client, request, approved=True):
    return await ok(
        client.post(f"/api/approvals/{request['id']}/decision", json={"approve": approved})
    )


class Mailbox:
    """Accepts what it is given, and hands over the replies it is told about."""

    def __init__(self):
        self.sent, self.drafts, self.waiting = [], [], []

    async def send(self, *, recipient, subject, body_text, **extras):
        self.sent.append(
            SimpleNamespace(recipient=recipient, subject=subject, body=body_text, extras=extras)
        )
        n = len(self.sent)
        return SendReceipt(
            provider_message_id=f"m{n}",
            thread_id=extras.get("thread_id", f"t{n}"),
            rfc_message_id=f"<m{n}@example.com>",
        )

    async def create_draft(self, *, recipient, subject, body_text):
        self.drafts.append(SimpleNamespace(recipient=recipient, subject=subject, body=body_text))
        return f"d{len(self.drafts)}"

    def reply(self, thread, text, sender, **values):
        self.waiting.append(
            InboundMail(
                id=f"r{len(self.waiting) + 1}",
                thread_id=thread,
                sender=sender,
                subject=values.pop("subject", "Re"),
                text=text,
                received_at=utcnow(),
                **values,
            )
        )

    async def replies(self, threads, *, days):
        return [m for m in self.waiting if m.thread_id in threads]


async def worker_run(maker, mailbox, settings, now=WORKDAY):
    """What the scheduled job does, at a time of our choosing."""
    async with maker() as s:
        counts = await run_due(s, settings, now=now)
        await s.commit()
        await OutreachDispatcher(s, mailbox).run()
        await sync_customers(s)
        await sync_investors(s)
        await s.commit()
    return counts


async def read_mail(maker, mailbox, settings):
    async with maker() as s:
        counts = await sync_replies(s, mailbox, settings)
        await s.commit()
    return counts


async def back_date(maker, moved):
    """Pretend everything sent so far was sent longer ago."""
    async with maker() as s:
        for entry in await s.scalars(
            select(SendLedger).where(SendLedger.dispatch_status == DispatchStatus.SENT)
        ):
            entry.completed_at -= moved
            entry.reserved_at -= moved
        await s.commit()


def site(**pages):
    """A reader that serves fixture pages in place of the internet."""

    async def read(domain):
        return [
            parse_page(f"https://{domain}/{'' if name == 'home' else name}", markup)
            for name, markup in pages.items()
        ]

    return read
