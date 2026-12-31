"""Public bounded-context contracts for the CRM module (zero SQLAlchemy)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AccountEntity:
    id: int
    name: str
    domain: str | None = None
    industry: str | None = None
    city: str | None = None
    country: str | None = None
    kind: str = "prospect"
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ContactEntity:
    id: int
    account_id: int
    full_name: str
    email: str | None = None
    title: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    created_at: datetime | None = None


class CrmRepositoryPort(Protocol):
    async def list_accounts(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[AccountEntity], int]: ...

    async def create_account(
        self,
        *,
        name: str,
        domain: str | None = None,
        industry: str | None = None,
        city: str | None = None,
        country: str | None = None,
    ) -> AccountEntity: ...

    async def list_contacts(
        self,
        *,
        account_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[ContactEntity], int]: ...

    async def create_contact(
        self,
        *,
        account_id: int,
        full_name: str,
        email: str | None = None,
        title: str | None = None,
        phone: str | None = None,
    ) -> ContactEntity: ...
