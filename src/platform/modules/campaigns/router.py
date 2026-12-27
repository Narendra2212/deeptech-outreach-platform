"""Thin FastAPI Router for Layered Email Campaigns (/api/v2/*).

Follows Postiz's backend layering strictly:
    DTO (schemas.py) >> Policy Guard (require_policy) >> Controller >> Manager/Service >> Repository

Zero SQLAlchemy, zero business logic, zero provider-specific branching.
All domain errors are mapped cleanly by src/platform/middleware/error_handler.py.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile

from packages.contracts.outreach import CharacterInfo, RewriteEmailResponse
from src.dashboard.backend.deps import Session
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
    CampaignAnalyticsResponse,
    CampaignListResponse,
    CampaignResponse,
    CreateCampaignRequest,
    CreateSuppressionRequest,
    DispatchCampaignRequest,
    DispatchCampaignResponse,
    ExcelImportResponse,
    ReasonRequest,
    RecordRevertRequest,
    SendingPolicyResponse,
    SuppressionResponse,
    SyncRepliesResponse,
    UpdateCampaignRequest,
    UpdateRecipientEmailRequest,
    UpdateSendingPolicyRequest,
)
from src.platform.security.policies import Action, CurrentActor, Section, require_policy

router = APIRouter(prefix="/api/v2", tags=["campaigns-v2"])


def _container(request: Request) -> PlatformContainer:
    return request.app.state.platform_container


def _ctrl(request: Request, session: Session) -> CampaignController:
    return _container(request).campaign_controller(session)


@router.get(
    "/channels",
    dependencies=[Depends(require_policy(Action.READ, Section.CHANNELS))],
)
async def list_mail_channels(request: Request) -> dict[str, object]:
    """Postiz IntegrationManager-style polymorphic listing of outbound mail channels."""
    return {"channels": _container(request).mail_manager.list_channels()}


@router.get(
    "/campaigns",
    response_model=CampaignListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_campaigns(
    request: Request,
    session: Session,
    actor: CurrentActor,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> CampaignListResponse:
    return await _ctrl(request, session).list_campaigns(actor=actor, limit=limit, offset=offset)


@router.post(
    "/campaigns",
    response_model=CampaignResponse,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.CAMPAIGNS))],
)
async def create_campaign(
    dto: CreateCampaignRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> CampaignResponse:
    result = await _ctrl(request, session).create_campaign(dto, actor=actor)
    await session.commit()
    return result


@router.get(
    "/campaigns/{campaign_id}",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def get_campaign(
    campaign_id: int, request: Request, session: Session, actor: CurrentActor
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
    session: Session,
    actor: CurrentActor,
) -> CampaignResponse:
    result = await _ctrl(request, session).update_campaign(campaign_id, dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/submit",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def submit_campaign(
    campaign_id: int, request: Request, session: Session, actor: CurrentActor
) -> CampaignResponse:
    result = await _ctrl(request, session).submit_for_approval(campaign_id, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/approve-and-start",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def approve_and_start_campaign(
    campaign_id: int, request: Request, session: Session, actor: CurrentActor
) -> CampaignResponse:
    result = await _ctrl(request, session).approve_and_start(campaign_id, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/pause",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def pause_campaign(
    campaign_id: int, dto: ReasonRequest, request: Request, session: Session, actor: CurrentActor
) -> CampaignResponse:
    result = await _ctrl(request, session).pause_campaign(campaign_id, dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/resume",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
)
async def resume_campaign(
    campaign_id: int, request: Request, session: Session, actor: CurrentActor
) -> CampaignResponse:
    result = await _ctrl(request, session).resume_campaign(campaign_id, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/cancel",
    response_model=CampaignResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def cancel_campaign(
    campaign_id: int, dto: ReasonRequest, request: Request, session: Session, actor: CurrentActor
) -> CampaignResponse:
    result = await _ctrl(request, session).cancel_campaign(campaign_id, dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/ai-draft",
    response_model=AIDraftCampaignResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_draft_campaign(
    campaign_id: int,
    dto: AIDraftCampaignRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> AIDraftCampaignResponse:
    result = await _ctrl(request, session).draft_with_ai(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/ai-rewrite",
    response_model=RewriteEmailResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_rewrite_draft(
    campaign_id: int,
    dto: AIRewriteDraftRequest,
    request: Request,
    session: Session,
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
async def list_agent_characters(request: Request, session: Session) -> list[CharacterInfo]:
    return await _ctrl(request, session).list_characters()


@router.get(
    "/suppressions",
    response_model=list[SuppressionResponse],
    dependencies=[Depends(require_policy(Action.READ, Section.SUPPRESSIONS))],
)
async def list_suppressions(
    request: Request, session: Session, actor: CurrentActor, limit: int = Query(500, ge=1, le=2000)
) -> list[SuppressionResponse]:
    return await _ctrl(request, session).list_suppressions(actor=actor, limit=limit)


@router.post(
    "/suppressions",
    response_model=SuppressionResponse,
    status_code=201,
    dependencies=[Depends(require_policy(Action.CREATE, Section.SUPPRESSIONS))],
)
async def add_suppression(
    dto: CreateSuppressionRequest, request: Request, session: Session, actor: CurrentActor
) -> SuppressionResponse:
    result = await _ctrl(request, session).add_suppression(dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/suppressions/{suppression_id}/lift",
    response_model=SuppressionResponse,
    dependencies=[Depends(require_policy(Action.DELETE, Section.SUPPRESSIONS, allow_agent=False))],
)
async def lift_suppression(
    suppression_id: int, dto: ReasonRequest, request: Request, session: Session, actor: CurrentActor
) -> SuppressionResponse:
    result = await _ctrl(request, session).lift_suppression(suppression_id, dto, actor=actor)
    await session.commit()
    return result


@router.get(
    "/sending-modes",
    response_model=list[SendingPolicyResponse],
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def list_sending_policies(
    request: Request, session: Session, actor: CurrentActor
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
    session: Session,
    actor: CurrentActor,
) -> SendingPolicyResponse:
    result = await _ctrl(request, session).update_sending_policy(area, dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/imports",
    response_model=ExcelImportResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def import_campaign_excel(
    campaign_id: int,
    request: Request,
    session: Session,
    actor: CurrentActor,
    file: UploadFile = File(...),
) -> ExcelImportResponse:
    content = await file.read()
    result = await _ctrl(request, session).import_excel(
        campaign_id,
        filename=file.filename or "recipients.xlsx",
        content=content,
        actor=actor,
    )
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/dispatch",
    response_model=DispatchCampaignResponse,
    dependencies=[Depends(require_policy(Action.DISPATCH, Section.CAMPAIGNS, allow_agent=False))],
)
async def dispatch_campaign_gmail(
    campaign_id: int,
    dto: DispatchCampaignRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> DispatchCampaignResponse:
    result = await _ctrl(request, session).dispatch_campaign(campaign_id, dto, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/sync-replies",
    response_model=SyncRepliesResponse,
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def sync_campaign_replies(
    campaign_id: int,
    request: Request,
    session: Session,
    actor: CurrentActor,
    days: int = Query(30, ge=1, le=90),
) -> SyncRepliesResponse:
    result = await _ctrl(request, session).sync_replies(campaign_id, days=days, actor=actor)
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/replies",
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def record_campaign_revert(
    campaign_id: int,
    dto: RecordRevertRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> dict:
    result = await _ctrl(request, session).record_revert(campaign_id, dto, actor=actor)
    await session.commit()
    return result


@router.get(
    "/campaigns/{campaign_id}/analytics",
    response_model=CampaignAnalyticsResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))],
)
async def get_campaign_analytics(
    campaign_id: int,
    request: Request,
    session: Session,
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
    session: Session,
    actor: CurrentActor,
) -> AIScrapeCampaignResponse:
    result = await _ctrl(request, session).scrape_and_fill(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )
    await session.commit()
    return result


@router.post(
    "/campaigns/{campaign_id}/ai-personalize",
    response_model=AIPersonalizeCampaignResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.CAMPAIGNS))],
)
async def ai_personalize_campaign(
    campaign_id: int,
    dto: AIPersonalizeCampaignRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> AIPersonalizeCampaignResponse:
    result = await _ctrl(request, session).personalize_saved_recipients(
        campaign_id,
        dto,
        actor=actor,
        trace_id=getattr(request.state, "request_id", None),
    )
    await session.commit()
    return result


@router.patch(
    "/campaigns/{campaign_id}/emails/{recipient_id}",
    dependencies=[Depends(require_policy(Action.UPDATE, Section.CAMPAIGNS))],
)
async def update_recipient_email(
    campaign_id: int,
    recipient_id: int,
    dto: UpdateRecipientEmailRequest,
    request: Request,
    session: Session,
    actor: CurrentActor,
) -> dict:
    result = await _ctrl(request, session).update_recipient_email(
        campaign_id, recipient_id, dto, actor=actor
    )
    await session.commit()
    return result
