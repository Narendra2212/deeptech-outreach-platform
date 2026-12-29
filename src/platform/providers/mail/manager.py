"""Postiz-style Polymorphic MailChannelManager.

Mirrors Postiz's ``IntegrationManager``:
- Discovers registered mail providers dynamically via ``@register_mail_channel``.
- Supports ``HIDDEN_MAIL_CHANNELS`` and ``DEFAULT_MAIL_CHANNEL`` env overrides.
- Zero provider-specific ``if`` checks in generic code.
"""

from __future__ import annotations

import os
from typing import Any

# Ensure built-in mail channels are registered on manager import.
from src.platform.providers.mail import (  # noqa: F401
    dryrun_provider,
    gmail_provider,
    smtp_provider,
)
from src.platform.providers.mail.base import (
    MailChannelAbstract,
    get_registered_mail_channels,
)


class MailChannelManager:
    """Polymorphic manager & factory for email delivery channels."""

    def is_hidden(self, identifier: str) -> bool:
        raw = os.getenv("HIDDEN_MAIL_CHANNELS", "")
        hidden = {c.strip().lower() for c in raw.split(",") if c.strip()}
        return identifier.lower() in hidden

    def visible_channel_classes(self) -> list[type[MailChannelAbstract]]:
        return [
            cls for cls in get_registered_mail_channels() if not self.is_hidden(cls.identifier)
        ]

    def get_channel(self, identifier: str) -> MailChannelAbstract:
        target = identifier.strip().lower()
        for cls in self.visible_channel_classes():
            if cls.identifier == target:
                return cls()
        raise KeyError(f"Mail channel '{identifier}' not found")

    def resolve_default(self, *, prefer_live: bool = True) -> MailChannelAbstract:
        override = os.getenv("DEFAULT_MAIL_CHANNEL", "").strip().lower()
        visible = self.visible_channel_classes()
        if override:
            for cls in visible:
                if cls.identifier == override:
                    return cls()
        if prefer_live:
            live = [cls for cls in visible if cls.is_live_transport]
            for cls in live:
                if cls.is_configured():
                    return cls()
            if live:
                return live[0]()
        return visible[0]() if visible else dryrun_provider.DryRunChannelProvider()

    def list_channels(self) -> list[dict[str, Any]]:
        """Non-secret inventory of all visible mail channels."""
        return [cls.describe_metadata() for cls in self.visible_channel_classes()]
