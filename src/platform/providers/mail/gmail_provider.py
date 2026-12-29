"""Google Gmail OAuth mail channel provider plugin."""

from __future__ import annotations

import os

from src.integrations.gmail import (
    GmailAuthError,
    GmailClient,
    GmailCredentials,
    GmailSendError,
    GmailTransientError,
)
from src.platform.errors import ExternalServiceError
from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailAmbiguousError,
    MailChannelAbstract,
    MailPreDispatchError,
    MailSendReceipt,
    classify_revert_text,
    register_mail_channel,
)


@register_mail_channel
class GmailChannelProvider(MailChannelAbstract):
    """Production Gmail API channel delegating to :class:`GmailClient`."""

    identifier = "gmail"
    display_name = "Google Gmail OAuth"
    priority = 10
    is_live_transport = True
    supports_reply_sync = True
    supports_drafts = True
    required_secrets = (
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_REFRESH_TOKEN",
        "GMAIL_SENDER_ADDRESS",
    )

    @classmethod
    def is_configured(cls) -> bool:
        return all(bool(os.getenv(k, "").strip()) for k in cls.required_secrets)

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
        try:
            creds = GmailCredentials.from_settings()
            client = GmailClient(creds)
            receipt = await client.send(
                recipient=recipient,
                subject=subject,
                body_text=body_text,
                reply_to=reply_to,
                thread_id=thread_id,
                references=references,
                unsubscribe_url=unsubscribe_url,
            )
            return MailSendReceipt(
                provider=self.identifier,
                provider_message_id=receipt.provider_message_id,
                thread_id=receipt.thread_id or receipt.provider_message_id,
                rfc_message_id=receipt.rfc_message_id,
            )
        except GmailTransientError as exc:
            raise MailAmbiguousError(f"Gmail send outcome unknown: {exc}") from exc
        except (GmailAuthError, GmailSendError) as exc:
            raise MailPreDispatchError(f"Gmail send failed: {exc}") from exc

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        if not threads:
            return []
        try:
            creds = GmailCredentials.from_settings()
            client = GmailClient(creds)
            inbound = await client.replies(threads, days=days)
            return [
                InboundReplyRecord(
                    provider_message_id=m.id,
                    thread_id=m.thread_id,
                    sender=m.sender,
                    subject=m.subject,
                    text=m.text,
                    received_at=m.received_at,
                    reply_class=classify_revert_text(m.text, is_automatic=m.is_automatic),
                )
                for m in inbound
            ]
        except (GmailAuthError, GmailTransientError) as exc:
            raise ExternalServiceError(f"Gmail reply sync failed: {exc}") from exc
