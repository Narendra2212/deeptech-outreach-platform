"""Backwards-compatible MailSenderPort facade backed by Postiz-style MailChannelManager."""

from __future__ import annotations

from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailChannelAbstract,
    MailSenderPort,
    MailSendReceipt,
    ReplyClassType,
    classify_revert_text,
    register_mail_channel,
)
from src.platform.providers.mail.dryrun_provider import DryRunChannelProvider
from src.platform.providers.mail.gmail_provider import GmailChannelProvider
from src.platform.providers.mail.manager import MailChannelManager

# Backwards-compatible aliases
GmailMailSenderAdapter = GmailChannelProvider
DryRunMailSenderAdapter = DryRunChannelProvider

__all__ = [
    "DryRunChannelProvider",
    "DryRunMailSenderAdapter",
    "GmailChannelProvider",
    "GmailMailSenderAdapter",
    "InboundReplyRecord",
    "MailChannelAbstract",
    "MailChannelManager",
    "MailSendReceipt",
    "MailSenderPort",
    "ReplyClassType",
    "classify_revert_text",
    "register_mail_channel",
]
