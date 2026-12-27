"""Versioned Pydantic v2 contracts between core API and apps/agent-service.

Dependency rule:
- Pure data contracts only (Pydantic + stdlib).
- ZERO SQLAlchemy, ZERO FastAPI, ZERO infrastructure imports.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class JellySignalDTO(StrictContract):
    """Companion UI expression & optional speech bubble emitted alongside AI results."""

    character: str = "scout"
    expression: str = "happy"
    message: str | None = None


class GuardrailIssueDTO(StrictContract):
    rule: str
    severity: Literal["block", "warn"] = "block"
    detail: str


class CompanyFactDTO(StrictContract):
    quote: str = Field(min_length=1, max_length=1000)
    url: str = Field(min_length=1, max_length=500)


class CampaignBriefDTO(StrictContract):
    topic: str = Field(min_length=1, max_length=300)
    ask: str = Field(min_length=1, max_length=300)
    sender_name: str = Field(min_length=1, max_length=200)
    audience: Literal["customers", "investors"] = "customers"
    steps_count: int = Field(default=3, ge=1, le=10)
    about_us: list[str] = Field(default_factory=list)
    verified_claims: list[str] = Field(default_factory=list)


class ProspectContextDTO(StrictContract):
    recipient_id: int
    full_name: str = Field(min_length=1, max_length=200)
    role: str | None = None
    organization: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    facts: list[CompanyFactDTO] = Field(default_factory=list)
    note: str | None = None
    extra_fields: dict[str, str] = Field(default_factory=dict)


class DraftSequenceRequest(StrictContract):
    trace_id: str = Field(min_length=1, max_length=128)
    campaign_id: int
    character: str = "scout"
    brief: CampaignBriefDTO
    prospects: list[ProspectContextDTO] = Field(min_length=1, max_length=25)


class DraftedEmailDTO(StrictContract):
    recipient_id: int
    step_position: int = Field(ge=1, le=10)
    subject: str | None = None
    body: str
    passed_guardrails: bool = True
    issues: list[GuardrailIssueDTO] = Field(default_factory=list)


class DraftSequenceResponse(StrictContract):
    trace_id: str
    campaign_id: int
    drafts: list[DraftedEmailDTO]
    tokens_used: int = 0
    model: str = "unknown"
    jelly: JellySignalDTO = Field(default_factory=JellySignalDTO)


class RewriteEmailRequest(StrictContract):
    trace_id: str = Field(min_length=1, max_length=128)
    character: str = "scout"
    subject: str | None = None
    body: str = Field(min_length=1, max_length=20_000)
    instruction: str = Field(min_length=2, max_length=1000)
    verified_claims: list[str] = Field(default_factory=list)


class RewriteEmailResponse(StrictContract):
    trace_id: str
    subject: str | None = None
    body: str
    passed_guardrails: bool = True
    issues: list[GuardrailIssueDTO] = Field(default_factory=list)
    tokens_used: int = 0
    jelly: JellySignalDTO = Field(default_factory=JellySignalDTO)


class SuggestNoteRequest(StrictContract):
    trace_id: str = Field(min_length=1, max_length=128)
    character: str = "scout"
    prospect: ProspectContextDTO
    topic: str = Field(min_length=1, max_length=300)


class SuggestNoteResponse(StrictContract):
    trace_id: str
    note: str
    passed_guardrails: bool = True
    issues: list[GuardrailIssueDTO] = Field(default_factory=list)
    tokens_used: int = 0
    jelly: JellySignalDTO = Field(default_factory=JellySignalDTO)


class CharacterInfo(StrictContract):
    id: str
    name: str
    role: str
    palette: Literal["lavender", "aqua", "pearl", "mint", "blush"]
    system_tone: str
    allowed_capabilities: list[str]


class ScrapeDiscoverRequest(StrictContract):
    trace_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=2, max_length=300)
    audience: Literal["customers", "investors"] = "investors"
    geography: str = Field(default="India", max_length=120)
    max_results: int = Field(default=10, ge=1, le=25)
    seed_urls: list[str] = Field(default_factory=list, max_length=25)
    character: str = "atlas"


class ScrapedProspectDTO(StrictContract):
    organization: str
    website: str
    full_name: str
    role: str | None = None
    email: str
    facts: list[CompanyFactDTO] = Field(default_factory=list)
    note: str | None = None


class ScrapeDiscoverResponse(StrictContract):
    trace_id: str
    query: str
    sites_scanned: int
    prospects: list[ScrapedProspectDTO] = Field(default_factory=list)
    skipped_sites: list[dict[str, str]] = Field(default_factory=list)
    jelly: JellySignalDTO = Field(default_factory=JellySignalDTO)
