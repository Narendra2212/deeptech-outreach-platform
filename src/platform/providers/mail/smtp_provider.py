"""SMTP mail channel provider plugin (GoDaddy, Zoho, Microsoft 365, etc.)."""

from __future__ import annotations

import os

from src.integrations.gmail.client import (
    GmailAuthError,
    GmailSendError,
    GmailTransientError,
)
from src.integrations.smtp import SmtpClient, SmtpCredentials
from src.platform.errors import ExternalServiceError
from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailAmbiguousError,
    MailChannelAbstract,
    MailPreDispatchError,
    MailSendReceipt,
    register_mail_channel,
)


@register_mail_channel
class SmtpChannelProvider(MailChannelAbstract):
    """Outbound SMTP channel delegating to :class:`SmtpClient`."""

    identifier = "smtp"
    display_name = "SMTP (GoDaddy / Custom Domain)"
    priority = 15
    is_live_transport = True
    supports_reply_sync = False
    supports_drafts = False
    required_secrets = (
        "SMTP_HOST",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_FROM",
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
            creds = SmtpCredentials.from_settings()
            client = SmtpClient(creds)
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
            raise MailAmbiguousError(f"SMTP send outcome unknown: {exc}") from exc
        except (GmailAuthError, GmailSendError) as exc:
            raise MailPreDispatchError(f"SMTP send failed: {exc}") from exc

    async def fetch_replies(
        self, threads: set[str], *, days: int = 30
    ) -> list[InboundReplyRecord]:
        return []
