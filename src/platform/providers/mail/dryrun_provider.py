"""Safe Dry-Run mail channel provider plugin for staging, preview & unit tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
import uuid

from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailboxMessageRecord,
    MailChannelAbstract,
    MailSendReceipt,
    register_mail_channel,
)


@register_mail_channel
class DryRunChannelProvider(MailChannelAbstract):
    """Non-network mail simulator that records dispatches and serves canned replies."""

    identifier = "gmail_dry_run"
    display_name = "Dry-Run Simulator (No External Mail)"
    priority = 999
    is_live_transport = False
    supports_reply_sync = True
    supports_drafts = False
    required_secrets = ()

    def __init__(self, *, canned_replies: list[InboundReplyRecord] | None = None) -> None:
        self.sent_log: list[dict[str, str]] = []
        self._canned_replies = canned_replies if canned_replies is not None else []

    @classmethod
    def is_configured(cls) -> bool:
        return True

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        thread_id: str | None = None,
        reply_to: str | None = None,
        references: str | None = None,
        unsubscribe_url: str | None = None,
    ) -> MailSendReceipt:
        msg_id = f"dry-{uuid.uuid4().hex[:12]}"
        tid = thread_id or f"thr-{uuid.uuid4().hex[:12]}"
        entry: dict[str, str] = {
            "recipient": recipient,
            "subject": subject,
            "body_text": body_text,
            "thread_id": tid,
        }
        if unsubscribe_url:
            entry["unsubscribe_url"] = unsubscribe_url
        if reply_to:
            entry["reply_to"] = reply_to
        if references:
            entry["references"] = references
        self.sent_log.append(entry)
        return MailSendReceipt(
            provider=self.identifier,
            provider_message_id=msg_id,
            thread_id=tid,
        )

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        del days
        return [r for r in self._canned_replies if r.thread_id in threads]

    async def fetch_mailbox_messages(
        self,
        *,
        folder: Literal["sent", "inbox"] = "sent",
        limit: int = 25,
    ) -> tuple[list[MailboxMessageRecord], bool, str | None]:
        now = datetime.now(UTC).replace(tzinfo=None)
        if folder == "sent":
            items = [
                MailboxMessageRecord(
                    provider_message_id=f"dry-msg-{idx}",
                    folder="sent",
                    sender="dry-run@local",
                    recipient=entry["recipient"],
                    subject=entry["subject"],
                    body_text=entry["body_text"],
                    snippet=entry["body_text"][:220],
                    sent_at=now,
                    thread_id=entry.get("thread_id"),
                )
                for idx, entry in enumerate(reversed(self.sent_log[-limit:]), start=1)
            ]
            return items, True, None
        items = [
            MailboxMessageRecord(
                provider_message_id=r.provider_message_id,
                folder="inbox",
                sender=r.sender,
                recipient="dry-run@local",
                subject=r.subject,
                body_text=r.text,
                snippet=r.text[:220],
                sent_at=r.received_at,
                thread_id=r.thread_id,
            )
            for r in self._canned_replies[:limit]
        ]
        return items, True, None
