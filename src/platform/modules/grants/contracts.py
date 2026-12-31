"""Public bounded-context contracts for the Grants module (zero SQLAlchemy)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class GrantApplicationEntity:
    id: int
    programme: str
    funder: str
    state: str
    currency: str = "INR"
    amount_requested: Decimal | None = None
    amount_awarded: Decimal | None = None
    closes_on: date | None = None
    submitted_on: date | None = None
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class GrantBudgetLineSummary:
    budget_line_id: int
    category: str
    sanctioned_amount: Decimal
    spent_amount: Decimal
    remaining_amount: Decimal


@dataclass(frozen=True, slots=True)
class GrantBudgetSummaryEntity:
    application_id: int
    programme: str
    currency: str
    sanctioned_total: Decimal
    spent_total: Decimal
    remaining_total: Decimal
    lines: list[GrantBudgetLineSummary]


class GrantsRepositoryPort(Protocol):
    async def list_applications(
        self,
        *,
        state: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[GrantApplicationEntity], int]: ...

    async def get_budget_summary(self, application_id: int) -> GrantBudgetSummaryEntity: ...
