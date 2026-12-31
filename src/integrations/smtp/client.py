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
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr, parsedate_to_datetime
import imaplib
import mimetypes
import re
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import dataclass

from bs4 import BeautifulSoup

from src.integrations.gmail.client import (
    GmailAuthError,
    GmailSendError,
    GmailTransientError,
    InboundMail,
    SendReceipt,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["SmtpClient", "SmtpCredentials", "_discover_imap_folder"]

DEFAULT_SMTP_PORT = 465
DEFAULT_IMAP_PORT = 993
_MSG_ID_RE = re.compile(r"<[^>\s]+>")
_IMAP_LIST_RE = re.compile(rb'\((?P<flags>[^)]*)\)\s+"?(?P<delim>[^"\s]+)"?\s+(?P<name>.+)$')
_SENT_FOLDER_CANDIDATES = (
    "sent",
    "sent items",
    "sent messages",
    "inbox.sent",
    "inbox/sent",
    "[gmail]/sent mail",
)


def _quote_imap_mailbox(name: str) -> str:
    cleaned = name.strip()
    if cleaned.startswith('"') and cleaned.endswith('"'):
        return cleaned
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _discover_imap_folder(conn, folder: str) -> str | None:
    """Resolve an IMAP folder name for 'inbox' or 'sent' across GoDaddy/M365/Gmail."""
    target = (folder or "sent").strip().lower()
    if target == "inbox":
        return "INBOX"

    status, raw_lines = conn.list()
    if status != "OK" or not raw_lines:
        return "Sent"

    parsed_boxes: list[tuple[str, str]] = []
    for line in raw_lines:
        raw = line if isinstance(line, bytes) else str(line).encode("utf-8", "ignore")
        match = _IMAP_LIST_RE.search(raw.strip())
        if not match:
            continue
        flags = match.group("flags").decode("utf-8", "ignore").lower()
        box_name = match.group("name").decode("utf-8", "ignore").strip().strip('"')
        parsed_boxes.append((flags, box_name))

    # 1. Prefer RFC 6154 \Sent special-use attribute
    for flags, box_name in parsed_boxes:
        if "\\sent" in flags:
            return _quote_imap_mailbox(box_name)

    # 2. Match common Sent folder names case-insensitively
    for _flags, box_name in parsed_boxes:
        if box_name.lower() in _SENT_FOLDER_CANDIDATES:
            return _quote_imap_mailbox(box_name)

    # 3. Fallback substring match for localized/nested Sent folders
    for _flags, box_name in parsed_boxes:
        if "sent" in box_name.lower():
            return _quote_imap_mailbox(box_name)

    return "Sent"


def _parse_port(raw: str | int | None, *, default: int = DEFAULT_SMTP_PORT) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        port = int(str(raw).strip())
    except ValueError as exc:
        raise GmailAuthError(f"Port must be a number, got {raw!r}.") from exc
    if not (1 <= port <= 65535):
        raise GmailAuthError(f"Port out of range: {port}.")
    return port


def _decode_header_text(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", "replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_body_text(msg) -> str:
    plain: list[str] = []
    rich: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_disposition() == "attachment":
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, "replace")
            if ctype == "text/plain":
                plain.append(decoded)
            elif ctype == "text/html":
                rich.append(BeautifulSoup(decoded, "html.parser").get_text("\n", strip=True))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, "replace")
            if msg.get_content_type() == "text/html":
                rich.append(BeautifulSoup(decoded, "html.parser").get_text("\n", strip=True))
            else:
                plain.append(decoded)
    return "\n".join(plain or rich).strip()


@dataclass(frozen=True)
class SmtpCredentials:
    """SMTP + optional IMAP credentials for custom-domain mailboxes (GoDaddy, M365, etc.)."""

    host: str
    port: int
    user: str
    password: str
    sender_address: str
    imap_host: str | None = None
    imap_port: int = DEFAULT_IMAP_PORT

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

        imap_host = str(settings.imap_host).strip() if getattr(settings, "imap_host", None) else None
        imap_port = _parse_port(getattr(settings, "imap_port", None), default=DEFAULT_IMAP_PORT)

        return cls(
            host=str(settings.smtp_host).strip(),
            port=_parse_port(settings.smtp_port, default=DEFAULT_SMTP_PORT),
            user=str(settings.smtp_user).strip(),
            password=str(settings.smtp_password).strip(),
            sender_address=str(settings.smtp_from).strip(),
            imap_host=imap_host or None,
            imap_port=imap_port,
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
        """SMTP supports sending, and reply reading when IMAP_HOST is configured."""
        if ability == "send":
            return True
        if ability == "read":
            return bool(self.credentials.imap_host)
        return False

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

    def _fetch_replies_sync(self, threads: set[str], *, days: int) -> list[InboundMail]:
        if not self.credentials.imap_host or not threads:
            return []
        normalized_threads = {t.strip().lower() for t in threads if t and t.strip()}
        if not normalized_threads:
            return []

        since_str = (datetime.now(UTC) - timedelta(days=max(1, days))).strftime("%d-%b-%Y")
        own_sender = self.credentials.sender_address.strip().lower()
        found: list[InboundMail] = []
        context = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(
            self.credentials.imap_host,
            self.credentials.imap_port,
            ssl_context=context,
            timeout=self.timeout,
        )
        try:
            conn.login(self.credentials.user, self.credentials.password)
            status, _ = conn.select("INBOX", readonly=True)
            if status != "OK":
                return []
            status, data = conn.search(None, "SINCE", since_str)
            if status != "OK" or not data or not data[0]:
                return []
            msg_nums = data[0].split()[-250:]
            for num in msg_nums:
                fstatus, fetched = conn.fetch(num, "(RFC822)")
                if fstatus != "OK" or not fetched or not isinstance(fetched[0], tuple):
                    continue
                raw_bytes = fetched[0][1]
                if not isinstance(raw_bytes, bytes):
                    continue
                parsed = message_from_bytes(raw_bytes)
                sender = parseaddr(parsed.get("From", ""))[1].strip().lower()
                if not sender or sender == own_sender:
                    continue

                header_refs = " ".join(
                    filter(None, [parsed.get("In-Reply-To"), parsed.get("References")])
                )
                ref_ids = {m.group(0).lower() for m in _MSG_ID_RE.finditer(header_refs)}
                matched_thread = next((t for t in ref_ids if t in normalized_threads), None)
                body_text = _extract_body_text(parsed)
                if matched_thread is None and sender.partition("@")[0] in ("mailer-daemon", "postmaster"):
                    # Bounce DSNs often quote the original Message-ID in the body.
                    body_ids = {m.group(0).lower() for m in _MSG_ID_RE.finditer(body_text)}
                    matched_thread = next((t for t in body_ids if t in normalized_threads), None)
                if matched_thread is None:
                    continue

                msg_id = (parsed.get("Message-ID") or f"imap-{num.decode('ascii', 'ignore')}").strip()
                subject = _decode_header_text(parsed.get("Subject"))
                auto_hdr = (parsed.get("Auto-Submitted") or "no").strip().lower()
                try:
                    dt = parsedate_to_datetime(parsed.get("Date", ""))
                    received_at = dt.astimezone(UTC).replace(tzinfo=None)
                except Exception:  # noqa: BLE001
                    received_at = datetime.now(UTC).replace(tzinfo=None)

                # Preserve original thread key casing if present in input set
                canonical_thread = next(
                    (orig for orig in threads if orig.strip().lower() == matched_thread),
                    matched_thread,
                )
                found.append(
                    InboundMail(
                        id=msg_id,
                        thread_id=canonical_thread,
                        sender=sender,
                        subject=subject,
                        text=body_text,
                        received_at=received_at,
                        is_automatic=(auto_hdr != "no"),
                    )
                )
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
        return found

    async def replies(self, threads: set[str], *, days: int = 7) -> list[InboundMail]:
        """Fetch replies & bounces matching sent Message-IDs over IMAP when IMAP_HOST is set."""
        if not self.credentials.imap_host or not threads:
            return []
        try:
            return await asyncio.to_thread(self._fetch_replies_sync, threads, days=days)
        except imaplib.IMAP4.error as exc:
            raise GmailAuthError(f"IMAP authentication/sync failed: {exc}") from exc
        except (OSError, TimeoutError) as exc:
            raise GmailTransientError(f"IMAP server unreachable: {exc}") from exc

    def _fetch_mailbox_messages_sync(self, *, folder: str, limit: int) -> list[dict]:
        if not self.credentials.imap_host:
            return []
        bounded_limit = max(1, min(limit, 50))
        context = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(
            self.credentials.imap_host,
            self.credentials.imap_port,
            ssl_context=context,
            timeout=self.timeout,
        )
        items: list[dict] = []
        try:
            conn.login(self.credentials.user, self.credentials.password)
            mailbox = _discover_imap_folder(conn, folder)
            if not mailbox:
                return []
            status, _ = conn.select(mailbox, readonly=True)
            if status != "OK":
                return []
            status, data = conn.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                return []
            msg_nums = list(reversed(data[0].split()[-bounded_limit:]))
            for num in msg_nums:
                fstatus, fetched = conn.fetch(num, "(RFC822)")
                if fstatus != "OK" or not fetched or not isinstance(fetched[0], tuple):
                    continue
                raw_bytes = fetched[0][1]
                if not isinstance(raw_bytes, bytes):
                    continue
                parsed = message_from_bytes(raw_bytes)
                msg_id = (parsed.get("Message-ID") or f"imap-{num.decode('ascii', 'ignore')}").strip()
                sender = parseaddr(parsed.get("From", ""))[1].strip() or _decode_header_text(
                    parsed.get("From")
                )
                recipient = parseaddr(parsed.get("To", ""))[1].strip() or _decode_header_text(
                    parsed.get("To")
                )
                subject = _decode_header_text(parsed.get("Subject")) or "(no subject)"
                body_text = _extract_body_text(parsed)
                try:
                    dt = parsedate_to_datetime(parsed.get("Date", ""))
                    sent_at = dt.astimezone(UTC).replace(tzinfo=None)
                except Exception:  # noqa: BLE001
                    sent_at = datetime.now(UTC).replace(tzinfo=None)

                items.append(
                    {
                        "provider_message_id": msg_id,
                        "folder": folder,
                        "sender": sender,
                        "recipient": recipient,
                        "subject": subject,
                        "body_text": body_text[:10_000],
                        "snippet": body_text[:220],
                        "sent_at": sent_at,
                        "thread_id": (parsed.get("In-Reply-To") or msg_id).strip(),
                        "rfc_message_id": msg_id,
                    }
                )
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
        return items

    async def list_mailbox_messages(
        self, *, folder: str = "sent", limit: int = 25
    ) -> list[dict]:
        """Fetch recent Sent or INBOX emails over IMAP (read-only)."""
        if not self.credentials.imap_host:
            return []
        try:
            return await asyncio.to_thread(
                self._fetch_mailbox_messages_sync, folder=folder, limit=limit
            )
        except imaplib.IMAP4.error as exc:
            raise GmailAuthError(f"IMAP mailbox read failed: {exc}") from exc
        except (OSError, TimeoutError) as exc:
            raise GmailTransientError(f"IMAP server unreachable: {exc}") from exc
