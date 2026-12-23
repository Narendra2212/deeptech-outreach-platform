"""Gmail integration: OAuth client and the outreach dispatch worker."""

from src.integrations.gmail.client import (
    GmailAuthError,
    GmailClient,
    GmailCredentials,
    GmailSendError,
    GmailTransientError,
    InboundMail,
    SendReceipt,
    build_mime_message,
)
from src.integrations.gmail.dispatcher import (
    DispatchOutcome,
    DispatchReport,
    MailSender,
    OutreachDispatcher,
)

__all__ = [
    "DispatchOutcome",
    "DispatchReport",
    "GmailAuthError",
    "GmailClient",
    "GmailCredentials",
    "GmailSendError",
    "GmailTransientError",
    "MailSender",
    "OutreachDispatcher",
    "InboundMail",
    "SendReceipt",
    "build_mime_message",
]
