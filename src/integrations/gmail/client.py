"""Gmail API client with OAuth 2.0 refresh-token authentication.

Deliberately built on ``httpx`` and the Gmail REST API rather than the Google
client libraries. The platform already depends on httpx, the surface needed here
is two endpoints, and adding ``google-api-python-client`` would pull a large
dependency tree for no benefit.

Scope
-----
Only ``gmail.send`` is required. A send-only scope cannot read the mailbox, so a
compromised token cannot exfiltrate mail — which matters more here than
convenience, because this client exists to contact investors.

What this module does not do
----------------------------
It does not decide *whether* to send. Authorisation, suppression and send-once
are enforced in :mod:`src.outreach.sending` before a dispatcher ever reaches
this client.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

import httpx

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "GmailAuthError",
    "GmailClient",
    "GmailCredentials",
    "GmailSendError",
    "GmailTransientError",
    "SendReceipt",
    "build_mime_message",
]

TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

#: Send-only. Requesting more would let a leaked token read the mailbox.
REQUIRED_SCOPE = "https://www.googleapis.com/auth/gmail.send"


class GmailAuthError(RuntimeError):
    """OAuth credentials are missing, rejected, or insufficiently scoped."""


class GmailSendError(RuntimeError):
    """Gmail refused the message. Retrying will not help."""


class GmailTransientError(RuntimeError):
    """The send may or may not have happened.

    Raised for timeouts and 5xx responses. Kept distinct from
    :class:`GmailSendError` because the caller must not retry an unconfirmed
    send: that is how a founder emails an investor twice.
    """


@dataclass(frozen=True)
class GmailCredentials:
    """OAuth 2.0 installed-app credentials with a long-lived refresh token.

    The refresh token is obtained once through an interactive consent flow and
    stored as a secret. No interactive flow runs in production.
    """

    client_id: str
    client_secret: str
    refresh_token: str
    sender_address: str

    @classmethod
    def from_settings(cls) -> "GmailCredentials":
        """Build from application settings.

        Raises:
            GmailAuthError: If any value is unset. Failing here beats
                discovering it mid-dispatch with a reserved ledger row.
        """
        from src.config.settings import get_settings

        settings = get_settings()
        missing = [
            name
            for name in (
                "gmail_client_id",
                "gmail_client_secret",
                "gmail_refresh_token",
                "gmail_sender_address",
            )
            if not getattr(settings, name, None)
        ]
        if missing:
            raise GmailAuthError(
                f"Gmail is not configured. Missing: {', '.join(missing)}."
            )

        return cls(
            client_id=settings.gmail_client_id,
            client_secret=settings.gmail_client_secret,
            refresh_token=settings.gmail_refresh_token,
            sender_address=settings.gmail_sender_address,
        )


@dataclass(frozen=True)
class SendReceipt:
    """Confirmation that Gmail accepted a message."""

    provider_message_id: str
    thread_id: str | None = None


def build_mime_message(
    *,
    sender: str,
    recipient: str,
    subject: str,
    body_text: str,
    reply_to: str | None = None,
) -> str:
    """Build a base64url-encoded RFC 5322 message for the Gmail API.

    Plain text only. HTML outreach to investors reads as bulk mail, and a
    multipart body would also mean the approved content hash no longer describes
    what the recipient sees.
    """
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(body_text)

    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


class GmailClient:
    """Sends a single message through the Gmail API."""

    def __init__(
        self,
        credentials: GmailCredentials,
        *,
        timeout: float = 30.0,
    ):
        self.credentials = credentials
        self.timeout = timeout
        self._access_token: str | None = None

    async def _refresh_access_token(self) -> str:
        """Exchange the refresh token for a short-lived access token."""
        payload = {
            "client_id": self.credentials.client_id,
            "client_secret": self.credentials.client_secret,
            "refresh_token": self.credentials.refresh_token,
            "grant_type": "refresh_token",
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(TOKEN_URL, data=payload)
        except httpx.TimeoutException as exc:
            # No message was sent, so this is safe to retry.
            raise GmailTransientError(f"Token refresh timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise GmailTransientError(f"Token refresh failed: {exc}") from exc

        if response.status_code != 200:
            raise GmailAuthError(
                f"Token refresh rejected ({response.status_code}). The refresh "
                f"token may have been revoked or expired."
            )

        data = response.json()
        token = data.get("access_token")
        if not token:
            raise GmailAuthError("Token response contained no access_token")

        granted = data.get("scope", "")
        if granted and REQUIRED_SCOPE not in granted:
            raise GmailAuthError(
                f"Token lacks {REQUIRED_SCOPE}. Granted scopes: {granted}"
            )

        self._access_token = token
        return token

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        reply_to: str | None = None,
    ) -> SendReceipt:
        """Send one message.

        Raises:
            GmailAuthError: Credentials rejected or wrongly scoped.
            GmailSendError: Gmail refused the message; retrying will not help.
            GmailTransientError: Outcome unknown. **Do not retry**; record the
                send as ambiguous and have a human confirm.
        """
        token = self._access_token or await self._refresh_access_token()
        raw = build_mime_message(
            sender=self.credentials.sender_address,
            recipient=recipient,
            subject=subject,
            body_text=body_text,
            reply_to=reply_to,
        )

        async def _post(bearer: str) -> httpx.Response:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                return await client.post(
                    SEND_URL,
                    json={"raw": raw},
                    headers={"Authorization": f"Bearer {bearer}"},
                )

        try:
            response = await _post(token)
            if response.status_code == 401:
                # Access token expired mid-flight. One refresh, then give up:
                # looping here risks repeated sends.
                token = await self._refresh_access_token()
                response = await _post(token)
        except httpx.TimeoutException as exc:
            raise GmailTransientError(
                f"Gmail send timed out; the outcome is unknown and must not be "
                f"retried: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise GmailTransientError(
                f"Gmail send failed in transit; outcome unknown: {exc}"
            ) from exc

        if response.status_code >= 500:
            raise GmailTransientError(
                f"Gmail returned {response.status_code}; outcome unknown"
            )
        if response.status_code == 403:
            raise GmailAuthError(
                "Gmail returned 403. The account may lack send permission or "
                "the scope is insufficient."
            )
        if response.status_code >= 400:
            raise GmailSendError(
                f"Gmail rejected the message ({response.status_code}): "
                f"{response.text[:300]}"
            )

        data: dict[str, Any] = response.json()
        message_id = data.get("id")
        if not message_id:
            # Accepted but unidentifiable: cannot prove delivery, cannot retry.
            raise GmailTransientError("Gmail accepted the send but returned no id")

        logger.info(
            "Gmail send accepted",
            provider_message_id=message_id,
            recipient_domain=recipient.partition("@")[2],
        )
        return SendReceipt(
            provider_message_id=message_id, thread_id=data.get("threadId")
        )
