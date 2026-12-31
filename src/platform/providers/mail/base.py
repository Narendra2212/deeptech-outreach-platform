"""Postiz-inspired Abstract Mail Channel Provider + registry decorator.

Mirrors Postiz's ``SocialAbstract`` & ``IntegrationManager`` pattern:
- Every outbound/inbound email transport inherits from :class:`MailChannelAbstract`
  and registers with ``@register_mail_channel``.
- Generic campaign services NEVER inspect provider identifiers with ``if``;
  they resolve channels through :class:`MailChannelManager`.
- Includes ``safe_fetch_replies`` (following Postiz's non-throwing external sync
  rule so an upstream timeout never breaks batch state).
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Literal, Protocol, TypeVar

from src.platform.errors import ExternalServiceError

logger = logging.getLogger(__name__)


class MailPreDispatchError(ExternalServiceError):
    """Provider rejected or failed before dispatch; safe to inspect/redraft."""


class MailAmbiguousError(ExternalServiceError):
    """Provider timed out or returned 5xx; outcome unknown, NEVER auto-retry."""

ReplyClassType = Literal[
    "interested",
    "question",
    "not_now",
    "out_of_office",
    "bounce",
    "unsubscribe",
    "other",
]


@dataclass(frozen=True, slots=True)
class MailSendReceipt:
    provider: str
    provider_message_id: str
    thread_id: str
    rfc_message_id: str | None = None


@dataclass(frozen=True, slots=True)
class InboundReplyRecord:
    provider_message_id: str
    thread_id: str
    sender: str
    subject: str
    text: str
    received_at: datetime
    reply_class: ReplyClassType


@dataclass(frozen=True, slots=True)
class MailboxMessageRecord:
    """A message fetched live from the user's connected mailbox (IMAP or Gmail)."""

    provider_message_id: str
    folder: Literal["sent", "inbox"]
    sender: str
    recipient: str
    subject: str
    body_text: str
    snippet: str
    sent_at: datetime
    thread_id: str | None = None
    rfc_message_id: str | None = None


class MailSenderPort(Protocol):
    identifier: ClassVar[str]
    supports_reply_sync: ClassVar[bool]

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
    ) -> MailSendReceipt: ...

    async def fetch_replies(
        self,
        threads: set[str],
        *,
        days: int = 30,
    ) -> list[InboundReplyRecord]: ...


_UNSUB_RE = re.compile(r"\b(unsubscribe|remove me|stop emailing|do not contact|opt out)\b", re.I)
_BOUNCE_RE = re.compile(
    r"\b(delivery status notification|undeliverable|address not found|mailbox full|mailer-daemon)\b",
    re.I,
)
_OOO_RE = re.compile(
    r"\b(out of office|auto[- ]?reply|on leave|away from my desk|vacation)\b", re.I
)
_NOT_NOW_RE = re.compile(
    r"\b(not interested|no thanks|pass for now|not a priority|maybe later|not looking)\b", re.I
)
_INTERESTED_RE = re.compile(
    r"\b(interested|let'?s talk|schedule|call|demo|calendar|sounds good|happy to chat|send deck)\b",
    re.I,
)
_QUESTION_RE = re.compile(r"\?|pricing|specs|more details|tell me more", re.I)


def classify_revert_text(text: str, *, is_automatic: bool = False) -> ReplyClassType:
    if _BOUNCE_RE.search(text):
        return "bounce"
    if _UNSUB_RE.search(text):
        return "unsubscribe"
    if is_automatic or _OOO_RE.search(text):
        return "out_of_office"
    if _NOT_NOW_RE.search(text):
        return "not_now"
    if _INTERESTED_RE.search(text):
        return "interested"
    if _QUESTION_RE.search(text):
        return "question"
    return "other"


class MailChannelAbstract(ABC):
    """Base contract for every email delivery & reply-tracking provider."""

    identifier: ClassVar[str]
    display_name: ClassVar[str]
    priority: ClassVar[int] = 100
    is_live_transport: ClassVar[bool] = True
    supports_reply_sync: ClassVar[bool] = False
    supports_drafts: ClassVar[bool] = False
    required_secrets: ClassVar[tuple[str, ...]] = ()

    @classmethod
    @abstractmethod
    def is_configured(cls) -> bool:
        """Return True when this channel has all required credentials configured."""

    @classmethod
    def describe_metadata(cls) -> dict[str, Any]:
        """Non-secret channel descriptor for UI & readiness endpoints."""
        return {
            "identifier": cls.identifier,
            "display_name": cls.display_name,
            "is_live_transport": cls.is_live_transport,
            "supports_reply_sync": cls.supports_reply_sync,
            "supports_drafts": cls.supports_drafts,
            "configured": cls.is_configured(),
            "required_secrets": list(cls.required_secrets),
        }

    @abstractmethod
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
    ) -> MailSendReceipt: ...

    @abstractmethod
    async def fetch_replies(
        self,
        threads: set[str],
        *,
        days: int = 30,
    ) -> list[InboundReplyRecord]: ...

    async def safe_fetch_replies(
        self,
        threads: set[str],
        *,
        days: int = 30,
    ) -> tuple[list[InboundReplyRecord], str | None]:
        """Postiz non-throwing external sync helper: catches & logs provider errors."""
        try:
            return await self.fetch_replies(threads, days=days), None
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Mail channel reply sync failed safely",
                extra={"channel": self.identifier, "error": str(exc)},
            )
            return [], str(exc)

    async def fetch_mailbox_messages(
        self,
        *,
        folder: Literal["sent", "inbox"] = "sent",
        limit: int = 25,
    ) -> tuple[list[MailboxMessageRecord], bool, str | None]:
        """Fetch live Sent/Inbox history from the mailbox when supported by this channel."""
        del folder, limit
        return (
            [],
            False,
            f"Channel '{self.identifier}' does not support live mailbox browsing.",
        )


_ChannelCls = TypeVar("_ChannelCls", bound=type[MailChannelAbstract])
_MAIL_CHANNEL_REGISTRY: dict[str, type[MailChannelAbstract]] = {}


def register_mail_channel(cls: _ChannelCls) -> _ChannelCls:
    """Declarative mail channel plugin registration (Postiz @PaymentProvider pattern)."""
    ident = getattr(cls, "identifier", "").strip().lower()
    if not ident:
        raise ValueError(f"Mail channel {cls.__name__} must define a non-empty identifier")
    _MAIL_CHANNEL_REGISTRY[ident] = cls
    return cls


def get_registered_mail_channels() -> list[type[MailChannelAbstract]]:
    return sorted(_MAIL_CHANNEL_REGISTRY.values(), key=lambda c: (c.priority, c.identifier))
