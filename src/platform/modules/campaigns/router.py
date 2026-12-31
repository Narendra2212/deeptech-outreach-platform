"""Thin FastAPI Router for Layered Email Campaigns (/api/v2/*).

Follows Postiz's backend layering strictly:
    DTO (schemas.py) >> Policy Guard (require_policy) >> Controller >> Manager/Service >> Repository

Zero SQLAlchemy, zero business logic, zero provider-specific branching.
All domain errors are mapped cleanly by src/platform/middleware/error_handler.py.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, Query, Request, UploadFile

from packages.contracts.outreach import CharacterInfo, RewriteEmailResponse, ScrapeDiscoverRequest
from src.config.settings import get_settings
from src.dashboard.backend.deps import ManagedSession
from src.integrations.mail_client import (
    active_mail_provider,
    configured_sender_address,
    is_mail_configured,
)
from src.platform.fx.container import PlatformContainer
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.schemas import (
    AIDraftCampaignRequest,
    AIDraftCampaignResponse,
    AIPersonalizeCampaignRequest,
    AIPersonalizeCampaignResponse,
    AIRewriteDraftRequest,
    AIScrapeCampaignRequest,
    AIScrapeCampaignResponse,
    ApproveMessagesResponse,
    ApproveRecipientEmailResponse,
    CampaignAnalyticsResponse,
    CampaignListResponse,
    CampaignReadinessResponse,
    CampaignResponse,
    ClearUnsentRecipientsResponse,
    CreateCampaignRequest,
    CreateSuppressionRequest,
    DeleteRecipientResponse,
    DirectUrlScrapeRequest,
    DirectUrlScrapeResponse,
    DispatchCampaignRequest,
    DispatchCampaignResponse,
    EnrichDomainsResponse,
    ExcelImportResponse,
    MailChannelsResponse,
    MailboxHistoryResponse,
    MailboxMessageDTO,
    ReasonRequest,
    RecordRevertRequest,
    RecordRevertResponse,
    SendingPolicyResponse,
    SentEmailHistoryResponse,
    SuppressionResponse,
    SyncRepliesResponse,
    TestEmailRequest,
    TestEmailResponse,
    UpdateCampaignRequest,
    UpdateRecipientEmailRequest,
    UpdateRecipientEmailResponse,
    UpdateSendingPolicyRequest,
)
from src.platform.security.policies import Action, CurrentActor, Section, require_policy

router = APIRouter(prefix="/api/v2", tags=["campaigns-v2"])


def _container(request: Request) -> PlatformContainer:
    return request.app.state.platform_container


def _ctrl(request: Request, session: ManagedSession) -> CampaignController:
    return _container(request).campaign_controller(session)


def _trigger_dispatch_task(job_id: int, dedupe_key: str) -> None:
    """Best-effort nudge to Celery; outbox_tick guarantees delivery even if Redis is down."""
    try:
        from src.scheduler.tasks import dispatch_campaign_job

        dispatch_campaign_job.apply_async((job_id,), task_id=dedupe_key, retry=False)
    except Exception:  # noqa: BLE001 - outbox relay guarantees eventual pickup
        pass


@router.get(
    "/channels",
    response_model=MailChannelsResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CHANNELS))],
)
async def list_mail_channels(request: Request) -> MailChannelsResponse:
    """Postiz IntegrationManager-style polymorphic listing of outbound mail channels."""
    return MailChannelsResponse(channels=_container(request).mail_manager.list_channels())


@router.get(
    "/campaigns/ready",
    response_model=CampaignReadinessResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def campaign_readiness(request: Request) -> CampaignReadinessResponse:
    """Report live outbound mail, AI agent-service, LLM key, and web-search readiness."""
    import os
    from src.platform.clients.agent_client import sync_agent_credentials_from_env

    settings = get_settings()
    mail_ready = is_mail_configured(settings)
    container = _container(request)
    channel = container.resolve_mail_sender()

    # Probe decoupled agent-service & self-heal synced Settings credentials if reachable
    agent_client = container.agent_client
    configured_url = getattr(agent_client, "configured_url", None)
    if configured_url is None:
        configured_url = getattr(agent_client, "_base_url", "") or ""
    agent_configured = bool(str(configured_url).strip())
    agent_reachable = False
    ai_ready = False
    ai_provider: str | None = None
    ai_model: str | None = None
    ai_warning: str | None = None

    if not agent_configured:
        ai_warning = (
            "Agent service is not configured. Set AGENT_SERVICE_URL "
            "(e.g. http://agent-service:8100) and AGENT_SERVICE_TOKEN."
        )
    else:
        try:
            await sync_agent_credentials_from_env(agent_client)
            prov_info = await agent_client.list_providers()
            agent_reachable = True
            active = prov_info.get("active") if isinstance(prov_info, dict) else {}
            if isinstance(active, dict):
                ai_provider = active.get("provider")
                ai_model = active.get("model")
                ai_ready = bool(active.get("has_external_llm"))
            if not ai_ready:
                ai_warning = (
                    "No AI API key configured — add GEMINI_API_KEY (free tier), GROQ_API_KEY, "
                    "XAI_API_KEY, or OPENAI_API_KEY in Settings for full AI personalization."
                )
        except Exception:  # noqa: BLE001
            ai_warning = (
                f"Agent service at {configured_url} is unreachable — check that the "
                "agent-service container is running and AGENT_SERVICE_TOKEN matches."
            )

    search_providers: list[str] = []
    if os.getenv("TAVILY_API_KEY", "").strip() or (settings.tavily_api_key or "").strip():
        search_providers.append("tavily")
    if os.getenv("SERPAPI_KEY", "").strip() or (settings.serpapi_key or "").strip():
        search_providers.append("serpapi")
    search_ready = bool(search_providers)
    search_warning = (
        None
        if search_ready
        else (
            "Neither TAVILY_API_KEY nor SERPAPI_KEY is configured — web search uses "
            "DuckDuckGo fallback (may return 0 results on cloud servers). Add a key in Settings "
            "or paste direct VC URLs."
        )
    )

    return CampaignReadinessResponse(
        mail_ready=mail_ready,
        mail_provider=active_mail_provider(settings),
        sender=configured_sender_address(settings) if mail_ready else None,
        supports_reply_sync=bool(getattr(channel, "supports_reply_sync", False)),
        opt_out_link=bool(settings.public_base_url),
        v2_dispatch_enabled=bool(settings.campaigns_v2_dispatch_enabled),
        cooldown_days=settings.outreach_cooldown_days,
        agent_service_configured=agent_configured,
        agent_service_reachable=agent_reachable,
        ai_ready=ai_ready,
        ai_provider=ai_provider,
        ai_model=ai_model,
        ai_warning=ai_warning,
        search_ready=search_ready,
        search_providers=search_providers,
        search_warning=search_warning,
    )


@router.get(
    "/campaigns/sent-history",
    response_model=SentEmailHistoryResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_sent_email_history(
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    search: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None, max_length=40),
    days: int | None = Query(default=30, ge=1, le=365),
    limit: int = Query(200, ge=1, le=500),
) -> SentEmailHistoryResponse:
    """List every email recorded in send_ledger across campaigns + active cooldown window."""
    data = await _ctrl(request, session).list_sent_history(
        actor=actor, search=search, status=status, days=days, limit=limit
    )
    return SentEmailHistoryResponse(**data)


@router.get(
    "/campaigns/mailbox-history",
    response_model=MailboxHistoryResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def fetch_live_mailbox_history(
    request: Request,
    folder: Literal["sent", "inbox"] = Query(default="sent"),
    limit: int = Query(default=25, ge=1, le=50),
) -> MailboxHistoryResponse:
    """Fetch recent Sent or Inbox emails live from IMAP or Gmail without holding a DB session."""
    settings = get_settings()
    channel = _container(request).resolve_mail_sender()
    provider_id = getattr(channel, "identifier", "mail")
    account = configured_sender_address(settings)

    if not hasattr(channel, "fetch_mailbox_messages"):
        return MailboxHistoryResponse(
            supported=False,
            provider=provider_id,
            folder=folder,
            account=account,
            reason=f"Channel '{provider_id}' does not support live mailbox browsing.",
            total=0,
            items=[],
        )

    records, supported, reason = await channel.fetch_mailbox_messages(
        folder=folder, limit=limit
    )
    items = [
        MailboxMessageDTO(
            provider_message_id=r.provider_message_id,
            folder=r.folder,
            sender=r.sender,
            recipient=r.recipient,
            subject=r.subject,
            body_text=r.body_text,
            snippet=r.snippet,
            sent_at=r.sent_at,
            thread_id=r.thread_id,
            rfc_message_id=r.rfc_message_id,
        )
        for r in records
    ]
    return MailboxHistoryResponse(
        supported=supported,
        provider=provider_id,
        folder=folder,
        account=account,
        reason=reason,
        total=len(items),
        items=items,
    )


@router.post(
    "/campaigns/scrape-urls",
    response_model=DirectUrlScrapeResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def scrape_direct_urls(
    dto: DirectUrlScrapeRequest,
    request: Request,
    actor: CurrentActor,
) -> DirectUrlScrapeResponse:
    """Scrape VC/company details directly from given URLs without holding a DB transaction open."""
    import uuid
    from src.platform.guardrails.pipeline import ActionPolicy

    container = _container(request)
    area = "fundraising" if dto.audience == "investors" else "sales"
    container.guardrails.check_pre(
        actor=actor,
        policy=ActionPolicy(
            action="campaigns.scrape_direct_urls",
            required_permission=f"{area}.write",
            allow_agent=True,
            max_batch_size=25,
        ),
        batch_size=len(dto.urls),
    )
    req = ScrapeDiscoverRequest(
        trace_id=getattr(request.state, "request_id", None) or uuid.uuid4().hex,
        query="direct url scrape",
        audience=dto.audience,
        geography="",
        max_results=len(dto.urls),
        seed_urls=dto.urls,
        character="atlas" if dto.audience == "investors" else "scout",
    )
    res = await container.agent_client.discover_prospects(req)
    return DirectUrlScrapeResponse(
        sites_scanned=res.sites_scanned,
        discovered=len(res.prospects),
        prospects=[p.model_dump() for p in res.prospects],
        skipped_sites=res.skipped_sites,
    )


@router.get(
    "/campaigns",
    response_model=CampaignListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_campaigns(
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    cursor: int | None = Query(default=None, ge=1),
) -> CampaignListResponse:
    return await _ctrl(request, session).list_campaigns(
        actor=actor, limit=limit, offset=offset, cursor=cursor
    )


@router.post(
    "/campaigns",
    response_model=CampaignResponse,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.CAMPAIGNS))],
)
async def create_campaign(
    dto: CreateCampaignRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> CampaignResponse:
    return await _ctrl(request, session).create_campaign(dto, actor=actor)


@router.get(
    "/campaigns/{campaign_id}",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def get_campaign(
    campaign_id: int, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).get_campaign(campaign_id, actor=actor)


@router.patch(
    "/campaigns/{campaign_id}",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def update_campaign(
    campaign_id: int,
    dto: UpdateCampaignRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> CampaignResponse:
    return await _ctrl(request, session).update_campaign(campaign_id, dto, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/submit",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def submit_campaign(
    campaign_id: int, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).submit_for_approval(campaign_id, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/approve-and-start",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def approve_and_start_campaign(
    campaign_id: int, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).approve_and_start(campaign_id, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/approve-messages",
    response_model=ApproveMessagesResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def approve_campaign_messages(
    campaign_id: int, request: Request, session: ManagedSession, actor: CurrentActor
) -> ApproveMessagesResponse:
    return await _ctrl(request, session).approve_pending_messages(campaign_id, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/pause",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def pause_campaign(
    campaign_id: int, dto: ReasonRequest, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).pause_campaign(campaign_id, dto, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/resume",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def resume_campaign(
    campaign_id: int, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).resume_campaign(campaign_id, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/cancel",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def cancel_campaign(
    campaign_id: int, dto: ReasonRequest, request: Request, session: ManagedSession, actor: CurrentActor
) -> CampaignResponse:
    return await _ctrl(request, session).cancel_campaign(campaign_id, dto, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/ai-draft",
    response_model=AIDraftCampaignResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_draft_campaign(
    campaign_id: int,
    dto: AIDraftCampaignRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> AIDraftCampaignResponse:
    return await _ctrl(request, session).draft_with_ai(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/campaigns/{campaign_id}/ai-rewrite",
    response_model=RewriteEmailResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_rewrite_draft(
    campaign_id: int,
    dto: AIRewriteDraftRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> RewriteEmailResponse:
    return await _ctrl(request, session).rewrite_draft(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/campaigns/agent/characters",
    response_model=list[CharacterInfo],
    dependencies=[Depends(require_policy(Action.READ, Section.AGENTS))],
)
async def list_agent_characters(request: Request) -> list[CharacterInfo]:
    return await _container(request).agent_client.list_characters()


@router.get(
    "/suppressions",
    response_model=list[SuppressionResponse],
    dependencies=[Depends(require_policy(Action.READ, Section.SUPPRESSIONS))],
)
async def list_suppressions(
    request: Request, session: ManagedSession, actor: CurrentActor, limit: int = Query(500, ge=1, le=2000)
) -> list[SuppressionResponse]:
    return await _ctrl(request, session).list_suppressions(actor=actor, limit=limit)


@router.post(
    "/suppressions",
    response_model=SuppressionResponse,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.SUPPRESSIONS))],
)
async def add_suppression(
    dto: CreateSuppressionRequest, request: Request, session: ManagedSession, actor: CurrentActor
) -> SuppressionResponse:
    return await _ctrl(request, session).add_suppression(dto, actor=actor)


@router.post(
    "/suppressions/{suppression_id}/lift",
    response_model=SuppressionResponse,
    dependencies=[Depends(require_policy(Action.DELETE, Section.SUPPRESSIONS, allow_agent=False))],
)
async def lift_suppression(
    suppression_id: int, dto: ReasonRequest, request: Request, session: ManagedSession, actor: CurrentActor
) -> SuppressionResponse:
    return await _ctrl(request, session).lift_suppression(suppression_id, dto, actor=actor)


@router.get(
    "/sending-modes",
    response_model=list[SendingPolicyResponse],
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_sending_policies(
    request: Request, session: ManagedSession, actor: CurrentActor
) -> list[SendingPolicyResponse]:
    return await _ctrl(request, session).list_sending_policies(actor=actor)


@router.post(
    "/sending-modes/{area}",
    response_model=SendingPolicyResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS, allow_agent=False))],
)
async def update_sending_policy(
    area: str,
    dto: UpdateSendingPolicyRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> SendingPolicyResponse:
    return await _ctrl(request, session).update_sending_policy(area, dto, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/imports",
    response_model=ExcelImportResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def import_campaign_excel(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    file: UploadFile = File(...),
) -> ExcelImportResponse:
    content = await file.read()
    return await _ctrl(request, session).import_excel(
        campaign_id,
        filename=file.filename or "recipients.xlsx",
        content=content,
        actor=actor,
    )


@router.post(
    "/campaigns/{campaign_id}/dispatch",
    response_model=DispatchCampaignResponse,
    status_code=202,
    dependencies=[Depends(require_policy(Action.DISPATCH, Section.CAMPAIGNS, allow_agent=False))],
)
async def dispatch_campaign_async(
    campaign_id: int,
    dto: DispatchCampaignRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> DispatchCampaignResponse:
    """Enqueue an async campaign dispatch via outbox and return 202 Accepted."""
    job, dedupe_key = await _ctrl(request, session).enqueue_dispatch_campaign(
        campaign_id,
        dto,
        actor=actor,
        idempotency_key=idempotency_key,
    )
    if job.job_id is not None:
        background_tasks.add_task(_trigger_dispatch_task, job.job_id, dedupe_key)
    return job


@router.get(
    "/campaigns/{campaign_id}/dispatches",
    response_model=list[DispatchCampaignResponse],
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_campaign_dispatches(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    limit: int = Query(20, ge=1, le=100),
) -> list[DispatchCampaignResponse]:
    return await _ctrl(request, session).list_dispatch_jobs(
        campaign_id, actor=actor, limit=limit
    )


@router.get(
    "/campaigns/{campaign_id}/dispatches/{job_id}",
    response_model=DispatchCampaignResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def get_campaign_dispatch(
    campaign_id: int,
    job_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> DispatchCampaignResponse:
    return await _ctrl(request, session).get_dispatch_job(
        campaign_id, job_id, actor=actor
    )


@router.post(
    "/campaigns/{campaign_id}/test",
    response_model=TestEmailResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS, allow_agent=False))],
)
async def send_campaign_test_email(
    campaign_id: int,
    dto: TestEmailRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> TestEmailResponse:
    result = await _ctrl(request, session).send_test_email(
        campaign_id, recipient_id=dto.recipient_id, actor=actor
    )
    return TestEmailResponse(**result)


@router.post(
    "/campaigns/{campaign_id}/sync-replies",
    response_model=SyncRepliesResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def sync_campaign_replies(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
    days: int = Query(30, ge=1, le=90),
) -> SyncRepliesResponse:
    return await _ctrl(request, session).sync_replies(campaign_id, days=days, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/replies",
    response_model=RecordRevertResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def record_campaign_revert(
    campaign_id: int,
    dto: RecordRevertRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> RecordRevertResponse:
    return await _ctrl(request, session).record_revert(campaign_id, dto, actor=actor)


@router.get(
    "/campaigns/{campaign_id}/analytics",
    response_model=CampaignAnalyticsResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def get_campaign_analytics(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> CampaignAnalyticsResponse:
    return await _ctrl(request, session).get_analytics(campaign_id, actor=actor)


@router.post(
    "/campaigns/{campaign_id}/ai-scrape",
    response_model=AIScrapeCampaignResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_scrape_campaign(
    campaign_id: int,
    dto: AIScrapeCampaignRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> AIScrapeCampaignResponse:
    from src.platform.clients.agent_client import sync_agent_credentials_from_env

    await sync_agent_credentials_from_env(_container(request).agent_client)
    return await _ctrl(request, session).scrape_and_fill(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/campaigns/{campaign_id}/enrich-domains",
    response_model=EnrichDomainsResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def enrich_campaign_domains(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> EnrichDomainsResponse:
    """Crawl each recipient's email domain website to enrich notes before AI personalization."""
    data = await _ctrl(request, session).enrich_recipient_domains(
        campaign_id,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )
    return EnrichDomainsResponse(**data)


@router.post(
    "/campaigns/{campaign_id}/ai-personalize",
    response_model=AIPersonalizeCampaignResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_personalize_campaign(
    campaign_id: int,
    dto: AIPersonalizeCampaignRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> AIPersonalizeCampaignResponse:
    from src.platform.clients.agent_client import sync_agent_credentials_from_env

    await sync_agent_credentials_from_env(_container(request).agent_client)
    return await _ctrl(request, session).personalize_saved_recipients(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )


@router.patch(
    "/campaigns/{campaign_id}/emails/{recipient_id}",
    response_model=UpdateRecipientEmailResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def update_recipient_email(
    campaign_id: int,
    recipient_id: int,
    dto: UpdateRecipientEmailRequest,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> UpdateRecipientEmailResponse:
    return await _ctrl(request, session).update_recipient_email(
        campaign_id, recipient_id, dto, actor=actor
    )


@router.post(
    "/campaigns/{campaign_id}/emails/{recipient_id}/approve",
    response_model=ApproveRecipientEmailResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def approve_recipient_email(
    campaign_id: int,
    recipient_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> ApproveRecipientEmailResponse:
    """Human-only content-hash approval for a single recipient draft."""
    return await _ctrl(request, session).approve_recipient_email(
        campaign_id, recipient_id, actor=actor
    )


@router.delete(
    "/campaigns/{campaign_id}/recipients/{recipient_id}",
    response_model=DeleteRecipientResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS, allow_agent=False))],
)
async def delete_campaign_recipient(
    campaign_id: int,
    recipient_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> DeleteRecipientResponse:
    """Remove a single unsent recipient from a campaign (keeps sent audit history safe)."""
    return await _ctrl(request, session).delete_recipient(
        campaign_id, recipient_id, actor=actor
    )


@router.delete(
    "/campaigns/{campaign_id}/recipients",
    response_model=ClearUnsentRecipientsResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS, allow_agent=False))],
)
async def clear_campaign_unsent_recipients(
    campaign_id: int,
    request: Request,
    session: ManagedSession,
    actor: CurrentActor,
) -> ClearUnsentRecipientsResponse:
    """Remove all unsent recipients from a campaign (e.g. clear an old Excel upload while keeping sent rows)."""
    return await _ctrl(request, session).clear_unsent_recipients(
        campaign_id, actor=actor
    )
