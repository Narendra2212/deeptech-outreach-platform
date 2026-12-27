"""Safe Dry-Run mail channel provider plugin for staging, preview & unit tests."""

from __future__ import annotations

import uuid

from src.platform.providers.mail.base import (
    InboundReplyRecord,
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
    ) -> MailSendReceipt:
        msg_id = f"dry-{uuid.uuid4().hex[:12]}"
        tid = thread_id or f"thr-{uuid.uuid4().hex[:12]}"
        self.sent_log.append(
            {
                "recipient": recipient,
                "subject": subject,
                "body_text": body_text,
                "thread_id": tid,
            }
        )
        return MailSendReceipt(
            provider=self.identifier,
            provider_message_id=msg_id,
            thread_id=tid,
        )

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        del days
        return [r for r in self._canned_replies if r.thread_id in threads]
