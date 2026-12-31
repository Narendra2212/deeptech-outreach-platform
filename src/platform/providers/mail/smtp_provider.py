"""SMTP mail channel provider plugin (GoDaddy, Zoho, Microsoft 365, etc.)."""

from __future__ import annotations

import os

from typing import Literal

from src.integrations.gmail.client import (
    GmailAuthError,
    GmailSendError,
    GmailTransientError,
)
from src.integrations.smtp import SmtpClient, SmtpCredentials
from src.platform.errors import ExternalServiceError
from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailboxMessageRecord,
    MailAmbiguousError,
    MailChannelAbstract,
    MailPreDispatchError,
    MailSendReceipt,
    classify_revert_text,
    register_mail_channel,
)


@register_mail_channel
class SmtpChannelProvider(MailChannelAbstract):
    """Outbound SMTP channel (+ optional IMAP reply sync) delegating to :class:`SmtpClient`."""

    identifier = "smtp"
    display_name = "SMTP / IMAP (GoDaddy / Custom Domain)"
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

    @classmethod
    def is_imap_configured(cls) -> bool:
        return bool(os.getenv("IMAP_HOST", "").strip())

    @classmethod
    def describe_metadata(cls) -> dict:
        meta = super().describe_metadata()
        meta["supports_reply_sync"] = cls.is_imap_configured()
        return meta

    def __init__(self) -> None:
        # Dynamic instance capability reflects whether IMAP_HOST is currently configured.
        self.supports_reply_sync = self.is_imap_configured()  # type: ignore[misc]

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
        if not threads or not self.is_imap_configured():
            return []
        try:
            creds = SmtpCredentials.from_settings()
            client = SmtpClient(creds)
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
            raise ExternalServiceError(f"IMAP reply sync failed: {exc}") from exc

    async def fetch_mailbox_messages(
        self,
        *,
        folder: Literal["sent", "inbox"] = "sent",
        limit: int = 25,
    ) -> tuple[list[MailboxMessageRecord], bool, str | None]:
        if not self.is_imap_configured():
            return (
                [],
                False,
                "SMTP is send-only. Add IMAP_HOST in Settings (e.g. imap.secureserver.net "
                "on port 993 for GoDaddy Workspace, or outlook.office365.com on port 993 for M365) "
                "to browse live Sent and Inbox history from your mailbox.",
            )
        try:
            creds = SmtpCredentials.from_settings()
            client = SmtpClient(creds)
            raw_items = await client.list_mailbox_messages(folder=folder, limit=limit)
            records = [
                MailboxMessageRecord(
                    provider_message_id=item["provider_message_id"],
                    folder=folder,
                    sender=item["sender"],
                    recipient=item["recipient"],
                    subject=item["subject"],
                    body_text=item["body_text"],
                    snippet=item["snippet"],
                    sent_at=item["sent_at"],
                    thread_id=item.get("thread_id"),
                    rfc_message_id=item.get("rfc_message_id"),
                )
                for item in raw_items
            ]
            return records, True, None
        except (GmailAuthError, GmailTransientError) as exc:
            return [], True, f"IMAP mailbox fetch failed: {exc}"
