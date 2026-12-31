"""Strict Pydantic v2 Request/Response DTOs for Fundraising API v2."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class StrictFundraisingDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateInvestorFirmRequest(StrictFundraisingDTO):
    name: str = Field(min_length=1, max_length=500)
    investor_type: str = Field(default="vc", min_length=1, max_length=100)
    website: str | None = Field(default=None, max_length=500)
    headquarters: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)


class InvestorFirmDTO(BaseModel):
    id: int
    name: str
    investor_type: str = "vc"
    website: str | None = None
    headquarters: str | None = None
    description: str | None = None
    created_at: datetime | None = None


class InvestorFirmListResponse(BaseModel):
    items: list[InvestorFirmDTO]
    total: int
    limit: int
    next_cursor: int | None = None


class CreateInvestorPersonRequest(StrictFundraisingDTO):
    firm_id: int | None = Field(default=None, ge=1)
    full_name: str = Field(min_length=1, max_length=300)
    work_email: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)


class InvestorPersonDTO(BaseModel):
    id: int
    firm_id: int | None = None
    full_name: str
    title: str | None = None
    work_email: str | None = None
    city: str | None = None
    linkedin_url: str | None = None
    created_at: datetime | None = None


class InvestorPersonListResponse(BaseModel):
    items: list[InvestorPersonDTO]
    total: int
    limit: int
    next_cursor: int | None = None


class FundraisingRoundDTO(BaseModel):
    id: int
    name: str
    stage: str
    status: str
    target_amount: Decimal | None = None
    currency: str = "INR"
    created_at: datetime | None = None


class FundraisingRoundListResponse(BaseModel):
    items: list[FundraisingRoundDTO]
    total: int
    limit: int
    next_cursor: int | None = None
