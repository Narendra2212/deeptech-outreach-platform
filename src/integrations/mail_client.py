"""Unified mail transport resolution (SMTP or Gmail OAuth).

Respects ``DEFAULT_MAIL_CHANNEL`` when set; otherwise picks whichever live
transport is configured (SMTP first when configured, else Gmail OAuth).
"""

from __future__ import annotations

import os
from typing import Any

from src.config.settings import Settings, get_settings
from src.integrations.gmail.client import GmailAuthError, GmailClient, GmailCredentials
from src.integrations.smtp.client import SmtpClient, SmtpCredentials


def is_gmail_configured(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return all(
        bool(v and str(v).strip())
        for v in (
            s.gmail_client_id,
            s.gmail_client_secret,
            s.gmail_refresh_token,
            s.gmail_sender_address,
        )
    )


def is_smtp_configured(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return all(
        bool(v and str(v).strip())
        for v in (
            s.smtp_host,
            s.smtp_user,
            s.smtp_password,
            s.smtp_from,
        )
    )


def active_mail_provider(settings: Settings | None = None) -> str | None:
    """Return ``"smtp"``, ``"gmail"``, or ``None`` if neither is configured."""
    s = settings or get_settings()
    preferred = os.getenv("DEFAULT_MAIL_CHANNEL", "").strip().lower()
    if preferred == "gmail" and is_gmail_configured(s):
        return "gmail"
    if preferred == "smtp" and is_smtp_configured(s):
        return "smtp"
    if is_smtp_configured(s):
        return "smtp"
    if is_gmail_configured(s):
        return "gmail"
    return None


def is_mail_configured(settings: Settings | None = None) -> bool:
    return active_mail_provider(settings) is not None


def configured_sender_address(settings: Settings | None = None) -> str | None:
    s = settings or get_settings()
    provider = active_mail_provider(s)
    if provider == "smtp":
        return str(s.smtp_from).strip()
    if provider == "gmail":
        return str(s.gmail_sender_address).strip()
    return None


def resolve_mail_client(settings: Settings | None = None) -> tuple[Any, str]:
    """Return ``(client, sender_address)`` for the active mail transport.

    Raises:
        GmailAuthError: When neither SMTP nor Gmail OAuth is fully configured.
    """
    s = settings or get_settings()
    provider = active_mail_provider(s)
    if provider == "smtp":
        creds = SmtpCredentials.from_settings()
        return SmtpClient(creds), creds.sender_address
    if provider == "gmail":
        creds = GmailCredentials.from_settings()
        return GmailClient(creds), creds.sender_address
    raise GmailAuthError(
        "No outbound email is configured. Set SMTP_HOST, SMTP_USER, SMTP_PASSWORD, "
        "SMTP_FROM (for GoDaddy/custom domain email) or Gmail OAuth credentials."
    )
