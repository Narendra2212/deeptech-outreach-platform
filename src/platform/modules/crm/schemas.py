"""Strict Pydantic v2 Request/Response DTOs for CRM API v2."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class StrictCrmDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateAccountRequest(StrictCrmDTO):
    name: str = Field(min_length=1, max_length=300)
    domain: str | None = Field(default=None, max_length=253)
    industry: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=100)


class AccountDTO(BaseModel):
    id: int
    name: str
    domain: str | None = None
    industry: str | None = None
    city: str | None = None
    country: str | None = None
    kind: str = "prospect"
    created_at: datetime | None = None


class AccountListResponse(BaseModel):
    items: list[AccountDTO]
    total: int
    limit: int
    next_cursor: int | None = None


class CreateContactRequest(StrictCrmDTO):
    account_id: int = Field(ge=1)
    full_name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    title: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)


class ContactDTO(BaseModel):
    id: int
    account_id: int
    full_name: str
    email: str | None = None
    title: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    created_at: datetime | None = None


class ContactListResponse(BaseModel):
    items: list[ContactDTO]
    total: int
    limit: int
    next_cursor: int | None = None
