"""SMTP client matching :class:`src.integrations.gmail.GmailClient`.

Built on Python's stdlib ``smtplib`` (run in a worker thread via
``asyncio.to_thread``) so zero extra dependencies are needed. Designed for
custom-domain mailboxes such as GoDaddy Workspace Email
(``smtpout.secureserver.net``, port ``465`` SSL or ``587`` STARTTLS) and
GoDaddy Microsoft 365 (``smtp.office365.com``, port ``587`` STARTTLS).

Reuses :class:`GmailAuthError`, :class:`GmailSendError`,
:class:`GmailTransientError`, and :class:`SendReceipt` so every existing
dispatcher, ledger check, and router handles SMTP identically to Gmail.
"""

from __future__ import annotations

import asyncio
import mimetypes
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid

from src.integrations.gmail.client import (
    GmailAuthError,
    GmailSendError,
    GmailTransientError,
    InboundMail,
    SendReceipt,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["SmtpClient", "SmtpCredentials"]

DEFAULT_SMTP_PORT = 465


def _parse_port(raw: str | int | None) -> int:
    if raw is None or str(raw).strip() == "":
        return DEFAULT_SMTP_PORT
    try:
        port = int(str(raw).strip())
    except ValueError as exc:
        raise GmailAuthError(f"SMTP_PORT must be a number, got {raw!r}.") from exc
    if not (1 <= port <= 65535):
        raise GmailAuthError(f"SMTP_PORT out of range: {port}.")
    return port


@dataclass(frozen=True)
class SmtpCredentials:
    """SMTP credentials for outbound mail."""

    host: str
    port: int
    user: str
    password: str
    sender_address: str

    @property
    def use_ssl(self) -> bool:
        return self.port == 465

    @classmethod
    def from_settings(cls) -> SmtpCredentials:
        """Build from application settings.

        Raises:
            GmailAuthError: If any required SMTP setting is missing.
        """
        from src.config.settings import get_settings

        settings = get_settings()
        mapping = {
            "SMTP_HOST": settings.smtp_host,
            "SMTP_USER": settings.smtp_user,
            "SMTP_PASSWORD": settings.smtp_password,
            "SMTP_FROM": settings.smtp_from,
        }
        missing = [name for name, val in mapping.items() if not (val and str(val).strip())]
        if missing:
            raise GmailAuthError(f"SMTP is not configured. Missing: {', '.join(missing)}.")

        return cls(
            host=str(settings.smtp_host).strip(),
            port=_parse_port(settings.smtp_port),
            user=str(settings.smtp_user).strip(),
            password=str(settings.smtp_password).strip(),
            sender_address=str(settings.smtp_from).strip(),
        )


def _build_email_message(
    *,
    sender: str,
    recipient: str,
    subject: str,
    body_text: str,
    reply_to: str | None = None,
    message_id: str | None = None,
    references: str | None = None,
    unsubscribe_url: str | None = None,
    attachments: Sequence[tuple[str, bytes]] = (),
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    if message_id:
        message["Message-ID"] = message_id
    if references:
        message["In-Reply-To"] = references
        message["References"] = references
    if unsubscribe_url:
        message["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content(body_text)
    for name, content in attachments:
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        maintype, _, subtype = kind.partition("/")
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
    return message


class SmtpClient:
    """Sends mail via SMTP with the same interface as :class:`GmailClient`."""

    def __init__(self, credentials: SmtpCredentials, *, timeout: float = 30.0):
        self.credentials = credentials
        self.timeout = timeout

    async def able_to(self, ability: str) -> bool:
        """SMTP supports sending only; drafts/reply sync/calendar are not enabled."""
        return ability == "send"

    def _send_sync(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        if self.credentials.use_ssl:
            with smtplib.SMTP_SSL(
                self.credentials.host,
                self.credentials.port,
                timeout=self.timeout,
                context=context,
            ) as server:
                server.login(self.credentials.user, self.credentials.password)
                server.send_message(message)
        else:
            with smtplib.SMTP(
                self.credentials.host,
                self.credentials.port,
                timeout=self.timeout,
            ) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(self.credentials.user, self.credentials.password)
                server.send_message(message)

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        reply_to: str | None = None,
        thread_id: str | None = None,
        references: str | None = None,
        unsubscribe_url: str | None = None,
        attachments: Sequence[tuple[str, bytes]] = (),
    ) -> SendReceipt:
        domain = self.credentials.sender_address.partition("@")[2] or None
        message_id = make_msgid(domain=domain)
        message = _build_email_message(
            sender=self.credentials.sender_address,
            recipient=recipient,
            subject=subject,
            body_text=body_text,
            reply_to=reply_to,
            message_id=message_id,
            references=references,
            unsubscribe_url=unsubscribe_url,
            attachments=attachments,
        )

        try:
            await asyncio.to_thread(self._send_sync, message)
        except smtplib.SMTPAuthenticationError as exc:
            raise GmailAuthError(
                f"SMTP authentication failed for {self.credentials.user} "
                f"at {self.credentials.host}:{self.credentials.port}: {exc}"
            ) from exc
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as exc:
            raise GmailSendError(f"SMTP refused the message: {exc}") from exc
        except (smtplib.SMTPException, OSError, TimeoutError) as exc:
            raise GmailTransientError(
                f"SMTP send outcome unknown; do not retry blindly: {exc}"
            ) from exc

        logger.info(
            "SMTP send accepted",
            host=self.credentials.host,
            recipient_domain=recipient.partition("@")[2],
        )
        return SendReceipt(
            provider_message_id=message_id,
            thread_id=thread_id or message_id,
            rfc_message_id=message_id,
        )

    async def create_draft(self, *, recipient: str, subject: str, body_text: str) -> str:
        raise GmailAuthError("SMTP does not support saving drafts in the mailbox.")

    async def replies(self, threads: set[str], *, days: int = 7) -> list[InboundMail]:
        return []
