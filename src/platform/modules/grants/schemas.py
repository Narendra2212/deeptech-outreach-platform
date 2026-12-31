"""Strict Pydantic v2 DTOs for Grants API v2."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class GrantApplicationDTO(BaseModel):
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


class GrantListResponse(BaseModel):
    items: list[GrantApplicationDTO]
    total: int
    limit: int
    next_cursor: int | None = None


class GrantBudgetLineDTO(BaseModel):
    budget_line_id: int
    category: str
    sanctioned_amount: Decimal
    spent_amount: Decimal
    remaining_amount: Decimal


class GrantBudgetSummaryResponse(BaseModel):
    application_id: int
    programme: str
    currency: str
    sanctioned_total: Decimal
    spent_total: Decimal
    remaining_total: Decimal
    lines: list[GrantBudgetLineDTO] = Field(default_factory=list)
