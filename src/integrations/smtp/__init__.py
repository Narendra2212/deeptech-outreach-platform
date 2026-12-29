"""SMTP mail client for custom-domain mailboxes (GoDaddy, Zoho, M365, etc.)."""

from src.integrations.smtp.client import (
    SmtpClient,
    SmtpCredentials,
)

__all__ = ["SmtpClient", "SmtpCredentials"]
