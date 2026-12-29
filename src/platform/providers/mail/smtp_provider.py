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
    MailChannelAbstract,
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
    ) -> MailSendReceipt:
        try:
            creds = SmtpCredentials.from_settings()
            client = SmtpClient(creds)
            receipt = await client.send(
                recipient=recipient,
                subject=subject,
                body_text=body_text,
                thread_id=thread_id,
            )
            return MailSendReceipt(
                provider=self.identifier,
                provider_message_id=receipt.provider_message_id,
                thread_id=receipt.thread_id or receipt.provider_message_id,
                rfc_message_id=receipt.rfc_message_id,
            )
        except (GmailAuthError, GmailSendError, GmailTransientError) as exc:
            raise ExternalServiceError(f"SMTP send failed: {exc}") from exc

    async def fetch_replies(
        self, threads: set[str], *, days: int = 30
    ) -> list[InboundReplyRecord]:
        return []
