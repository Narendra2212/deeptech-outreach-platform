"""Public bounded-context contracts for the Fundraising module (zero SQLAlchemy)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class InvestorFirmEntity:
    id: int
    name: str
    investor_type: str = "vc"
    website: str | None = None
    headquarters: str | None = None
    description: str | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class InvestorPersonEntity:
    id: int
    firm_id: int | None
    full_name: str
    title: str | None = None
    work_email: str | None = None
    city: str | None = None
    linkedin_url: str | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class FundraisingRoundEntity:
    id: int
    name: str
    stage: str
    status: str
    target_amount: Decimal | None = None
    currency: str = "INR"
    created_at: datetime | None = None


class FundraisingRepositoryPort(Protocol):
    async def list_firms(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorFirmEntity], int]: ...

    async def create_firm(
        self,
        *,
        name: str,
        investor_type: str = "vc",
        website: str | None = None,
        headquarters: str | None = None,
        description: str | None = None,
    ) -> InvestorFirmEntity: ...

    async def list_people(
        self,
        *,
        firm_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorPersonEntity], int]: ...

    async def create_person(
        self,
        *,
        firm_id: int | None,
        full_name: str,
        work_email: str | None = None,
        title: str | None = None,
        city: str | None = None,
    ) -> InvestorPersonEntity: ...

    async def list_rounds(
        self,
        *,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[FundraisingRoundEntity], int]: ...
