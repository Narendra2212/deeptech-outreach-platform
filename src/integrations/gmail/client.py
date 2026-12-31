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
import mimetypes
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from typing import Any

import httpx
from bs4 import BeautifulSoup

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "GmailAuthError",
    "GmailClient",
    "GmailCredentials",
    "GmailSendError",
    "GmailTransientError",
    "InboundMail",
    "SendReceipt",
    "build_mime_message",
]

TOKEN_URL = "https://oauth2.googleapis.com/token"
API_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
SEND_URL = f"{API_URL}/messages/send"

#: Send-only. Requesting more would let a leaked token read the mailbox.
REQUIRED_SCOPE = "https://www.googleapis.com/auth/gmail.send"

#: What each ability needs. Reading replies and leaving drafts are extras the
#: owner grants by consenting to a wider scope; without them the rest works.
_SCOPE = "https://www.googleapis.com/auth/gmail."
_CALENDAR = "https://www.googleapis.com/auth/calendar"
_ALL_MAIL = "https://mail.google.com/"
ABILITIES = {
    "send": {REQUIRED_SCOPE, f"{_SCOPE}compose", f"{_SCOPE}modify", _ALL_MAIL},
    "draft": {f"{_SCOPE}compose", f"{_SCOPE}modify", _ALL_MAIL},
    "read": {f"{_SCOPE}readonly", f"{_SCOPE}modify", _ALL_MAIL},
    "calendar": {f"{_CALENDAR}.events", _CALENDAR},
    "freebusy": {f"{_CALENDAR}.freebusy", f"{_CALENDAR}.readonly", _CALENDAR},
}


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
    def from_settings(cls) -> GmailCredentials:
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
            raise GmailAuthError(f"Gmail is not configured. Missing: {', '.join(missing)}.")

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
    rfc_message_id: str | None = None


@dataclass(frozen=True)
class InboundMail:
    """A message somebody sent into one of our conversations."""

    id: str
    thread_id: str
    sender: str
    subject: str
    text: str
    received_at: datetime
    #: Marked by the sender's system as an automatic answer.
    is_automatic: bool = False

    @property
    def is_from_mail_system(self) -> bool:
        return self.sender.partition("@")[0] in ("mailer-daemon", "postmaster")


def build_mime_message(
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
        self._scopes: set[str] = set()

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

        self._scopes = set(data.get("scope", "").split())
        if self._scopes and not self._scopes & ABILITIES["send"]:
            raise GmailAuthError(
                f"Token lacks {REQUIRED_SCOPE}. Granted scopes: {' '.join(self._scopes)}"
            )

        self._access_token = token
        return token

    async def able_to(self, ability: str) -> bool:
        """Whether the owner granted this. Scopes are known once a token is issued."""
        if not self._access_token:
            await self._refresh_access_token()
        return bool(self._scopes & ABILITIES[ability])

    async def _call(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        """A Gmail call that sends nothing, so any failure is safe to repeat."""
        for attempt in (1, 2):
            token = self._access_token or await self._refresh_access_token()
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.request(
                        method,
                        path if path.startswith("https:") else f"{API_URL}{path}",
                        headers={"Authorization": f"Bearer {token}"},
                        **options,
                    )
            except httpx.HTTPError as exc:
                raise GmailTransientError(f"Gmail could not be reached: {exc}") from exc
            if response.status_code != 401 or attempt == 2:
                break
            self._access_token = None
        if response.status_code in (401, 403):
            raise GmailAuthError(f"Gmail refused access ({response.status_code})")
        if response.status_code >= 400:
            raise GmailTransientError(f"Gmail returned {response.status_code}")
        return response.json()

    async def create_draft(self, *, recipient: str, subject: str, body_text: str) -> str:
        """Leave a message in the owner's Drafts folder. Returns its id."""
        if not await self.able_to("draft"):
            raise GmailAuthError(
                "Gmail has not been given permission to create drafts (gmail.compose)"
            )
        raw = build_mime_message(
            sender=self.credentials.sender_address,
            recipient=recipient,
            subject=subject,
            body_text=body_text,
        )
        made = await self._call("POST", "/drafts", json={"message": {"raw": raw}})
        return made["id"]

    async def replies(self, threads: set[str], *, days: int = 7) -> list[InboundMail]:
        """Mail others sent into these conversations.

        Only messages in conversations we started are opened. The rest of the
        mailbox is listed by id and left unread.
        """
        found: list[InboundMail] = []
        page: str | None = None
        while True:
            params = {"q": f"newer_than:{days}d -from:me", "maxResults": 100}
            if page:
                params["pageToken"] = page
            listing = await self._call("GET", "/messages", params=params)
            for item in listing.get("messages", []):
                if item["threadId"] in threads:
                    whole = await self._call(
                        "GET", f"/messages/{item['id']}", params={"format": "full"}
                    )
                    if "SENT" not in whole.get("labelIds", []):
                        found.append(read_message(whole))
            page = listing.get("nextPageToken")
            if not page:
                return found

    async def list_mailbox_messages(
        self, *, folder: str = "sent", limit: int = 25
    ) -> list[dict[str, Any]]:
        """Fetch recent Sent or Inbox messages from Gmail (requires gmail.readonly scope)."""
        if not await self.able_to("read"):
            raise GmailAuthError(
                "Gmail token lacks gmail.readonly scope — reconnect Gmail OAuth with read scope to browse live mailbox history."
            )
        bounded_limit = max(1, min(limit, 50))
        q = "in:sent" if folder == "sent" else "in:inbox"
        listing = await self._call("GET", "/messages", params={"q": q, "maxResults": bounded_limit})
        items: list[dict[str, Any]] = []
        for entry in listing.get("messages", [])[:bounded_limit]:
            whole = await self._call("GET", f"/messages/{entry['id']}", params={"format": "full"})
            headers = _headers(whole)
            body_text = _text_of(whole.get("payload", {})) or whole.get("snippet", "")
            sent_at = datetime.fromtimestamp(int(whole["internalDate"]) / 1000, UTC).replace(
                tzinfo=None
            )
            items.append(
                {
                    "provider_message_id": whole["id"],
                    "folder": folder,
                    "sender": parseaddr(headers.get("from", ""))[1] or headers.get("from", ""),
                    "recipient": parseaddr(headers.get("to", ""))[1] or headers.get("to", ""),
                    "subject": headers.get("subject", "(no subject)"),
                    "body_text": body_text[:10_000],
                    "snippet": (whole.get("snippet") or body_text[:220])[:220],
                    "sent_at": sent_at,
                    "thread_id": whole.get("threadId"),
                    "rfc_message_id": headers.get("message-id"),
                }
            )
        return items

    async def _message_id_header(self, message_id: str) -> str | None:
        """The Message-ID Gmail really used. Only known when reading is allowed."""
        if not self._scopes & ABILITIES["read"]:
            return None
        try:
            data = await self._call(
                "GET",
                f"/messages/{message_id}",
                params={"format": "metadata", "metadataHeaders": "Message-ID"},
            )
        except (GmailAuthError, GmailTransientError):
            # The message has gone. Not knowing its header must not cast doubt on that.
            return None
        return _headers(data).get("message-id")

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
        """Send one message.

        Raises:
            GmailAuthError: Credentials rejected or wrongly scoped.
            GmailSendError: Gmail refused the message; retrying will not help.
            GmailTransientError: Outcome unknown. **Do not retry**; record the
                send as ambiguous and have a human confirm.
        """
        token = self._access_token or await self._refresh_access_token()
        message_id = make_msgid(domain=self.credentials.sender_address.partition("@")[2] or None)
        raw = build_mime_message(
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
        payload = {"raw": raw} | ({"threadId": thread_id} if thread_id else {})

        async def _post(bearer: str) -> httpx.Response:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                return await client.post(
                    SEND_URL,
                    json=payload,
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
                f"Gmail send timed out; the outcome is unknown and must not be " f"retried: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise GmailTransientError(
                f"Gmail send failed in transit; outcome unknown: {exc}"
            ) from exc

        if response.status_code >= 500:
            raise GmailTransientError(f"Gmail returned {response.status_code}; outcome unknown")
        if response.status_code == 403:
            raise GmailAuthError(
                "Gmail returned 403. The account may lack send permission or "
                "the scope is insufficient."
            )
        if response.status_code >= 400:
            raise GmailSendError(
                f"Gmail rejected the message ({response.status_code}): " f"{response.text[:300]}"
            )

        data: dict[str, Any] = response.json()
        sent_id = data.get("id")
        if not sent_id:
            # Accepted but unidentifiable: cannot prove delivery, cannot retry.
            raise GmailTransientError("Gmail accepted the send but returned no id")

        logger.info(
            "Gmail send accepted",
            provider_message_id=sent_id,
            recipient_domain=recipient.partition("@")[2],
        )
        return SendReceipt(
            provider_message_id=sent_id,
            thread_id=data.get("threadId"),
            rfc_message_id=await self._message_id_header(sent_id) or message_id,
        )


def _headers(message: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])}


def _text_of(part: dict[str, Any]) -> str:
    """The plain text of a message, or its HTML with the tags removed."""
    plain, rich = [], []
    stack = [part]
    while stack:
        node = stack.pop(0)
        stack.extend(node.get("parts", []))
        data = node.get("body", {}).get("data")
        if not data or node.get("filename"):
            continue
        text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        if node.get("mimeType") == "text/plain":
            plain.append(text)
        elif node.get("mimeType") == "text/html":
            rich.append(BeautifulSoup(text, "html.parser").get_text("\n", strip=True))
    return "\n".join(plain or rich).strip()


def read_message(message: dict[str, Any]) -> InboundMail:
    headers = _headers(message)
    automatic = headers.get("auto-submitted", "no").lower() != "no"
    return InboundMail(
        id=message["id"],
        thread_id=message["threadId"],
        sender=parseaddr(headers.get("from", ""))[1].lower(),
        subject=headers.get("subject", ""),
        text=_text_of(message.get("payload", {})) or message.get("snippet", ""),
        received_at=datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC).replace(
            tzinfo=None
        ),
        is_automatic=automatic,
    )
