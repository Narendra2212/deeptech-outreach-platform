"""Mail about accounts: invitations, confirmations and new passwords.

These go only to the person concerned, because they or an administrator just
asked for it. They are not outreach and never pass through campaigns. Nothing
here logs an address or a link.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from src.config.settings import Settings

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Letter:
    to: str
    subject: str
    text: str


def sender() -> Any | None:
    """The company's mailbox (SMTP or Gmail), or nothing when not connected."""
    from src.integrations.gmail import GmailAuthError
    from src.integrations.mail_client import resolve_mail_client

    try:
        client, _ = resolve_mail_client()
        return client
    except GmailAuthError:
        return None


def can_mail(settings: Settings) -> bool:
    """A link in a mail needs an address the company chose, never the caller's word for it."""
    return bool(settings.public_base_url) and sender() is not None


def address_of(settings: Settings, page: str) -> str:
    base = (settings.public_base_url or "").rstrip("/")
    clean_page = page.lstrip("/")
    if settings.primary_ui_path.rstrip("/") == "/app":
        return f"{base}/app/{clean_page}"
    return f"{base}/ui/#/{clean_page}"


async def deliver(letter: Letter) -> bool:
    """Send one. A failure is reported, never raised: the account change stands."""
    client = sender()
    if client is None:
        return False
    try:
        await client.send(recipient=letter.to, subject=letter.subject, body_text=letter.text)
    except Exception as exc:  # noqa: BLE001 - any failure means the same to the caller
        logger.warning("Account mail was not sent", error=type(exc).__name__)
        return False
    return True


def write(settings: Settings, to: str, subject: str, *lines: str) -> Letter:
    name = settings.company_name
    body = "\n\n".join((*lines, "If you did not expect this, you can ignore it or tell your "
                        "administrator.", name))  # fmt: skip
    return Letter(to, f"{subject} – {name}", body)
