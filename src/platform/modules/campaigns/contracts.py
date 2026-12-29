"""Public bounded-context contracts for the Campaigns module.

Other modules may import ONLY from this file (never repository.py, ORM models,
or internal helpers). Conversely, Campaigns accesses CRM and Fundraising data
strictly through `ContactDirectoryPort` and `InvestorDirectoryPort`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DirectoryPersonDTO:
    """Normalized contact or investor projection needed by Campaigns."""

    person_id: int
    full_name: str
    email: str | None
    organization: str
    role: str | None = None
    last_reply_class: str | None = None
    last_replied_at: datetime | None = None
    last_reply_snippet: str | None = None


class ContactDirectoryPort(Protocol):
    """Port into the CRM bounded context (customers audience)."""

    async def ensure_contact(
        self,
        *,
        email: str,
        full_name: str,
        organization: str,
        role: str | None = None,
    ) -> int: ...

    async def get_contact_summary(self, contact_id: int) -> DirectoryPersonDTO | None: ...

    async def record_reply_activity(
        self,
        *,
        contact_id: int,
        lead_id: int | None,
        reply_class: str,
        snippet: str,
        occurred_at: datetime,
        actor: str = "mail_sync",
    ) -> None: ...


class InvestorDirectoryPort(Protocol):
    """Port into the Fundraising bounded context (investors audience)."""

    async def ensure_investor(
        self,
        *,
        email: str,
        full_name: str,
        organization: str,
        role: str | None = None,
    ) -> int: ...

    async def get_investor_summary(self, person_id: int) -> DirectoryPersonDTO | None: ...

    async def record_reply_activity(
        self,
        *,
        person_id: int,
        target_id: int | None,
        reply_class: str,
        snippet: str,
        occurred_at: datetime,
        actor: str = "mail_sync",
    ) -> None: ...
