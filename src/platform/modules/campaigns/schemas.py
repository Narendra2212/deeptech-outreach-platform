"""Strict Pydantic v2 Request/Response DTOs for Email Campaigns API v2."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts.outreach import DraftedEmailDTO, JellySignalDTO, ProspectContextDTO
from src.platform.modules.campaigns.domain import AudienceType, CampaignStateType, SendingModeType


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class StepDTO(StrictDTO):
    position: int = Field(ge=1, le=10)
    wait_days: int = Field(default=5, ge=0, le=90)
    subject: str | None = Field(default=None, max_length=400)
    body: str = Field(min_length=1, max_length=20_000)


class CreateCampaignRequest(StrictDTO):
    name: str = Field(min_length=1, max_length=200)
    audience: AudienceType
    sender_name: str = Field(min_length=1, max_length=200)
    daily_limit: int = Field(default=20, ge=1, le=50)
    round_id: int | None = None
    then_nurture: bool = False
    brief: dict | None = None
    steps: list[StepDTO] = Field(min_length=1, max_length=10)


class UpdateCampaignRequest(StrictDTO):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    sender_name: str | None = Field(default=None, min_length=1, max_length=200)
    daily_limit: int | None = Field(default=None, ge=1, le=50)
    then_nurture: bool | None = None
    steps: list[StepDTO] | None = Field(default=None, min_length=1, max_length=10)


class ReasonRequest(StrictDTO):
    reason: str = Field(min_length=3, max_length=2000)


class CampaignResponse(BaseModel):
    id: int
    name: str
    audience: AudienceType
    state: CampaignStateType
    sender_name: str
    daily_limit: int
    round_id: int | None = None
    then_nurture: bool = False
    paused_reason: str | None = None
    created_by: str
    approved_by: str | None = None
    started_at: datetime | None = None
    steps: list[StepDTO] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CampaignListResponse(BaseModel):
    items: list[CampaignResponse]
    total: int
    limit: int
    offset: int
    next_cursor: int | None = None


class MailChannelsResponse(BaseModel):
    channels: list[dict[str, Any]] = Field(default_factory=list)


class ApproveMessagesResponse(BaseModel):
    campaign_id: int
    approved_messages: int


class ApproveRecipientEmailResponse(BaseModel):
    campaign_id: int
    recipient_id: int
    approved: bool
    approved_by: str
    approved_at: datetime


class RecordRevertResponse(BaseModel):
    campaign_id: int
    recipient_id: int
    reply_class: str


class UpdateRecipientEmailResponse(BaseModel):
    campaign_id: int
    recipient_id: int
    updated: bool


class AIDraftCampaignRequest(StrictDTO):
    character: str = "scout"
    topic: str = Field(min_length=1, max_length=300)
    ask: str = Field(min_length=1, max_length=300)
    about_us: list[str] = Field(default_factory=list)
    verified_claims: list[str] = Field(default_factory=list)
    prospects: list[ProspectContextDTO] = Field(min_length=1, max_length=25)
    strict_guardrails: bool = False


class AIDraftCampaignResponse(BaseModel):
    campaign_id: int
    trace_id: str
    saved_recipients: int
    tokens_used: int
    model: str
    drafts: list[DraftedEmailDTO]
    jelly: JellySignalDTO


class AIRewriteDraftRequest(StrictDTO):
    character: str = "scout"
    subject: str | None = None
    body: str = Field(min_length=1, max_length=20_000)
    instruction: str = Field(min_length=2, max_length=1000)
    verified_claims: list[str] = Field(default_factory=list)


class CreateSuppressionRequest(StrictDTO):
    scope: Literal["email", "domain"]
    value: str = Field(min_length=3, max_length=320)
    reason: str = Field(min_length=3, max_length=1000)


class SuppressionResponse(BaseModel):
    id: int
    scope: Literal["email", "domain"]
    value: str
    reason: str
    is_active: bool
    created_at: datetime | None = None


class UpdateSendingPolicyRequest(StrictDTO):
    mode: SendingModeType
    new_people_a_day: int = Field(default=5, ge=1, le=50)
    reason: str = Field(min_length=3, max_length=1000)


class SendingPolicyResponse(BaseModel):
    area: str
    mode: SendingModeType
    new_people_a_day: int
    reason: str
    changed_by: str
    changed_at: datetime


class ExcelImportResponse(BaseModel):
    campaign_id: int
    filename: str
    detected_columns: list[str]
    imported: int
    skipped_duplicate: int
    blocked_suppressed: int
    invalid_count: int
    invalid_rows: list[dict]


class DispatchCampaignRequest(StrictDTO):
    limit: int = Field(default=20, ge=1, le=50)
    dry_run: bool = False


class DispatchCampaignResponse(BaseModel):
    job_id: int | None = None
    status: Literal["queued", "running", "completed", "failed", "ambiguous"] = "completed"
    campaign_id: int
    dry_run: bool
    provider: str | None = None
    attempted: int = 0
    sent: int = 0
    failed: int = 0
    ambiguous: int = 0
    skipped_suppressed: int = 0
    error_detail: str | None = None
    results: list[dict] = Field(default_factory=list)
    created_at: datetime | None = None
    finished_at: datetime | None = None


class TestEmailRequest(StrictDTO):
    recipient_id: int


class TestEmailResponse(BaseModel):
    campaign_id: int
    sent_to: str
    provider: str


class CampaignReadinessResponse(BaseModel):
    mail_ready: bool
    mail_provider: str | None = None
    sender: str | None = None
    supports_reply_sync: bool = False
    opt_out_link: bool = False
    v2_dispatch_enabled: bool = True
    cooldown_days: int = 7
    agent_service_configured: bool = False
    agent_service_reachable: bool = False
    ai_ready: bool = False
    ai_provider: str | None = None
    ai_model: str | None = None
    ai_warning: str | None = None
    search_ready: bool = False
    search_providers: list[str] = Field(default_factory=list)
    search_warning: str | None = None


class SentEmailHistoryItemDTO(BaseModel):
    ledger_id: int
    campaign_id: int | None = None
    campaign_name: str | None = None
    recipient_email: str
    recipient_name: str | None = None
    organization: str | None = None
    subject: str | None = None
    body_text: str | None = None
    sequence_step: int = 1
    provider: str
    status: str
    sent_at: datetime | None = None
    reserved_at: datetime | None = None
    thread_id: str | None = None
    rfc_message_id: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    error_detail: str | None = None


class SentEmailHistoryResponse(BaseModel):
    cooldown_days: int
    total: int
    items: list[SentEmailHistoryItemDTO]


class MailboxMessageDTO(BaseModel):
    provider_message_id: str
    folder: Literal["sent", "inbox"]
    sender: str
    recipient: str
    subject: str
    body_text: str
    snippet: str
    sent_at: datetime
    thread_id: str | None = None
    rfc_message_id: str | None = None


class MailboxHistoryResponse(BaseModel):
    supported: bool
    provider: str
    folder: Literal["sent", "inbox"]
    account: str | None = None
    reason: str | None = None
    total: int
    items: list[MailboxMessageDTO] = Field(default_factory=list)


class DirectUrlScrapeRequest(StrictDTO):
    urls: list[str] = Field(min_length=1, max_length=25)
    audience: AudienceType = "investors"


class DirectUrlScrapeResponse(BaseModel):
    sites_scanned: int
    discovered: int
    prospects: list[dict]
    skipped_sites: list[dict[str, str]] = Field(default_factory=list)


class EnrichDomainsResponse(BaseModel):
    campaign_id: int
    domains_scanned: int
    recipients_enriched: int
    skipped_freemail: int
    skipped_sites: list[dict[str, str]] = Field(default_factory=list)


class DeleteRecipientResponse(BaseModel):
    campaign_id: int
    recipient_id: int
    deleted: bool


class ClearUnsentRecipientsResponse(BaseModel):
    campaign_id: int
    deleted: int
    kept_sent: int


class RecordRevertRequest(StrictDTO):
    recipient_id: int
    reply_text: str = Field(min_length=1, max_length=10_000)
    reply_class: str | None = None


class SyncRepliesResponse(BaseModel):
    campaign_id: int
    supported: bool = True
    provider: str | None = None
    reason: str | None = None
    threads_checked: int
    new_reverts: int
    auto_suppressed: int


class DailySeriesPointDTO(BaseModel):
    date: str
    sent: int
    reverted: int
    failed: int


class FunnelStageDTO(BaseModel):
    stage: str
    count: int


class ReplyBreakdownDTO(BaseModel):
    name: str
    count: int


class EmailTrackingRowDTO(BaseModel):
    recipient_id: int
    message_id: int | None = None
    full_name: str
    email: str
    organization: str
    role: str | None = None
    step: int
    subject: str
    body_preview: str
    body_text: str = ""
    note: str | None = None
    is_approved: bool = False
    approved_by: str | None = None
    approved_at: datetime | None = None
    status: Literal["queued", "sent", "failed", "ambiguous", "reverted", "suppressed"]
    sent_at: datetime | None = None
    provider: str | None = None
    provider_message_id: str | None = None
    thread_id: str | None = None
    reverted: bool = False
    reply_class: str | None = None
    replied_at: datetime | None = None
    reply_snippet: str | None = None
    error_detail: str | None = None


class CampaignAnalyticsSummaryDTO(BaseModel):
    total_recipients: int
    sent: int
    queued: int
    approved_ready: int = 0
    pending_approval: int = 0
    failed: int
    ambiguous: int = 0
    suppressed: int
    reverted: int
    reply_rate_pct: float
    interested: int
    bounced: int
    unsubscribed: int


class CampaignAnalyticsResponse(BaseModel):
    campaign_id: int
    campaign_name: str
    state: CampaignStateType
    summary: CampaignAnalyticsSummaryDTO
    daily_series: list[DailySeriesPointDTO]
    funnel: list[FunnelStageDTO]
    reply_breakdown: list[ReplyBreakdownDTO]
    emails: list[EmailTrackingRowDTO]


class AIScrapeCampaignRequest(StrictDTO):
    query: str = Field(min_length=2, max_length=300)
    geography: str = Field(default="India", max_length=120)
    max_results: int = Field(default=10, ge=1, le=25)
    seed_urls: list[str] = Field(default_factory=list, max_length=25)
    character: str = "atlas"
    auto_personalize: bool = True
    topic: str | None = Field(default=None, max_length=300)
    ask: str | None = Field(default=None, max_length=300)


class AIScrapeCampaignResponse(BaseModel):
    campaign_id: int
    trace_id: str
    sites_scanned: int
    discovered: int
    imported: int
    skipped_duplicate: int
    blocked_suppressed: int
    personalized: int = 0
    skipped_sites: list[dict[str, str]] = Field(default_factory=list)
    jelly: JellySignalDTO


class AIPersonalizeCampaignRequest(StrictDTO):
    character: str = "scout"
    topic: str | None = Field(default=None, max_length=300)
    ask: str | None = Field(default=None, max_length=300)
    about_us: list[str] = Field(default_factory=list)
    verified_claims: list[str] = Field(default_factory=list)
    recipient_ids: list[int] | None = None
    max_recipients: int = Field(default=25, ge=1, le=25)


class AIPersonalizeCampaignResponse(BaseModel):
    campaign_id: int
    trace_id: str
    personalized: int
    flagged: int
    tokens_used: int
    model: str
    jelly: JellySignalDTO


class UpdateRecipientEmailRequest(StrictDTO):
    subject: str = Field(min_length=1, max_length=400)
    body_text: str = Field(min_length=1, max_length=20_000)
