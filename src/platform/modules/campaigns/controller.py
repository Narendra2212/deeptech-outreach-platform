"""Email Campaigns Controller — Policy Enforcement Point + DTO Orchestration.

Responsibilities (SRP):
1. Audience-scoped RBAC & AgentGuardrailPipeline pre-flight checks.
2. Coordinate CampaignService with decoupled OutreachAgentPort (never touches SQLAlchemy!).
3. Post-flight deterministic guardrail verification (DNC suppression, placeholders, HITL state).
4. Map domain entities -> strict Pydantic Response DTOs.
"""

from __future__ import annotations

import uuid
from collections import defaultdict

from packages.contracts.outreach import (
    CampaignBriefDTO,
    CharacterInfo,
    DraftSequenceRequest,
    ProspectContextDTO,
    RewriteEmailRequest,
    RewriteEmailResponse,
    ScrapeDiscoverRequest,
)
from src.platform.clients.agent_client import OutreachAgentPort
from src.platform.errors import ForbiddenError, ValidationError
from src.platform.guardrails.pipeline import ActionPolicy, ActorContext, AgentGuardrailPipeline
from src.platform.modules.campaigns.domain import (
    AUDIENCE_AREA,
    AudienceType,
    CampaignEntity,
    CampaignStepVO,
)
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
    CampaignResponse,
    ClearUnsentRecipientsResponse,
    CreateCampaignRequest,
    CreateSuppressionRequest,
    DeleteRecipientResponse,
    DispatchCampaignRequest,
    DispatchCampaignResponse,
    EmailTrackingRowDTO,
    ExcelImportResponse,
    ReasonRequest,
    RecordRevertRequest,
    RecordRevertResponse,
    SendingPolicyResponse,
    StepDTO,
    SuppressionResponse,
    SyncRepliesResponse,
    UpdateCampaignRequest,
    UpdateRecipientEmailRequest,
    UpdateRecipientEmailResponse,
    UpdateSendingPolicyRequest,
)
from src.platform.utils.excel_parser import ParsedRecipientRow
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)


def _to_campaign_dto(entity: CampaignEntity) -> CampaignResponse:
    return CampaignResponse(
        id=entity.id or 0,
        name=entity.name,
        audience=entity.audience,
        state=entity.state,
        sender_name=entity.sender_name,
        daily_limit=entity.daily_limit,
        round_id=entity.round_id,
        then_nurture=entity.then_nurture,
        paused_reason=entity.paused_reason,
        created_by=entity.created_by,
        approved_by=entity.approved_by,
        started_at=entity.started_at,
        steps=[
            StepDTO(
                position=s.position,
                wait_days=s.wait_days,
                subject=s.subject,
                body=s.body,
            )
            for s in entity.steps
        ],
        created_at=entity.created_at,
        updated_at=entity.updated_at,
    )


class CampaignController:
    def __init__(
        self,
        *,
        campaigns: CampaignService,
        tracking: CampaignTrackingService,
        suppressions: SuppressionService,
        policies: SendingPolicyService,
        agent_client: OutreachAgentPort,
        guards: AgentGuardrailPipeline,
    ) -> None:
        self._campaigns = campaigns
        self._tracking = tracking
        self._suppressions = suppressions
        self._policies = policies
        self._agent = agent_client
        self._guards = guards

    async def list_campaigns(
        self,
        *,
        actor: ActorContext,
        limit: int = 50,
        offset: int = 0,
        cursor: int | None = None,
    ) -> CampaignListResponse:
        audiences: list[AudienceType] = []
        if actor.can("sales.read"):
            audiences.append("customers")
        if actor.can("fundraising.read"):
            audiences.append("investors")
        items, total = await self._campaigns.list_campaigns(
            audiences=audiences, limit=limit, offset=offset, cursor=cursor
        )
        next_cursor = items[-1].id if len(items) == limit and items[-1].id is not None else None
        return CampaignListResponse(
            items=[_to_campaign_dto(e) for e in items],
            total=total,
            limit=limit,
            offset=offset,
            next_cursor=next_cursor,
        )

    async def get_campaign(self, campaign_id: int, *, actor: ActorContext) -> CampaignResponse:
        entity = await self._campaigns.get_campaign(campaign_id)
        if not actor.can(f"{entity.area}.read"):
            raise ForbiddenError(f"Missing '{entity.area}.read' permission.")
        return _to_campaign_dto(entity)

    async def create_campaign(
        self,
        dto: CreateCampaignRequest,
        *,
        actor: ActorContext,
    ) -> CampaignResponse:
        area = AUDIENCE_AREA[dto.audience]
        policy = ActionPolicy(
            action="campaigns.create",
            required_permission=f"{area}.write",
            allow_agent=True,
            force_draft_for_agent=True,
        )
        self._guards.check_pre(actor=actor, policy=policy)
        self._guards.enforce_hitl_state(actor, "draft", policy)

        steps = [
            CampaignStepVO(
                position=s.position,
                wait_days=s.wait_days,
                subject=s.subject,
                body=s.body,
            )
            for s in dto.steps
        ]
        created = await self._campaigns.create_campaign(
            name=dto.name,
            audience=dto.audience,
            sender_name=dto.sender_name,
            created_by=f"agent:{actor.agent_id}" if actor.kind == "agent" else actor.actor_id,
            daily_limit=dto.daily_limit,
            round_id=dto.round_id,
            then_nurture=dto.then_nurture,
            brief=dto.brief,
            steps=steps,
        )
        return _to_campaign_dto(created)

    async def update_campaign(
        self,
        campaign_id: int,
        dto: UpdateCampaignRequest,
        *,
        actor: ActorContext,
    ) -> CampaignResponse:
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.update",
                required_permission=f"{existing.area}.write",
                allow_agent=True,
            ),
        )
        steps = (
            [
                CampaignStepVO(
                    position=s.position,
                    wait_days=s.wait_days,
                    subject=s.subject,
                    body=s.body,
                )
                for s in dto.steps
            ]
            if dto.steps is not None
            else None
        )
        updated = await self._campaigns.update_campaign(
            campaign_id,
            name=dto.name,
            sender_name=dto.sender_name,
            daily_limit=dto.daily_limit,
            then_nurture=dto.then_nurture,
            steps=steps,
        )
        return _to_campaign_dto(updated)

    async def submit_for_approval(self, campaign_id: int, *, actor: ActorContext) -> CampaignResponse:
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.submit",
                required_permission=f"{existing.area}.write",
                allow_agent=True,
            ),
        )
        return _to_campaign_dto(await self._campaigns.submit_for_approval(campaign_id))

    async def approve_and_start(self, campaign_id: int, *, actor: ActorContext) -> CampaignResponse:
        """HUMAN-ONLY action — AI agents are hard-blocked at the controller guardrail."""
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.approve_and_start",
                required_permission=f"{existing.area}.approve",
                allow_agent=False,
            ),
        )
        approved = await self._campaigns.approve_and_start(campaign_id, approver=actor.actor_id)
        # Bind content-hashed approvals to all staged messages before any dispatch can occur.
        await self._tracking.approve_campaign_messages(campaign_id, approver=actor.actor_id)
        return _to_campaign_dto(approved)

    async def approve_pending_messages(
        self, campaign_id: int, *, actor: ActorContext
    ) -> ApproveMessagesResponse:
        """HUMAN-ONLY action — bind content-hash approvals to newly added or edited drafts."""
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.approve_messages",
                required_permission=f"{existing.area}.approve",
                allow_agent=False,
            ),
        )
        count = await self._tracking.approve_campaign_messages(campaign_id, approver=actor.actor_id)
        return ApproveMessagesResponse(campaign_id=campaign_id, approved_messages=count)

    async def pause_campaign(
        self, campaign_id: int, dto: ReasonRequest, *, actor: ActorContext
    ) -> CampaignResponse:
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.pause",
                required_permission=f"{existing.area}.write",
                allow_agent=False,
            ),
        )
        return _to_campaign_dto(await self._campaigns.pause(campaign_id, reason=dto.reason))

    async def resume_campaign(self, campaign_id: int, *, actor: ActorContext) -> CampaignResponse:
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.resume",
                required_permission=f"{existing.area}.approve",
                allow_agent=False,
            ),
        )
        return _to_campaign_dto(await self._campaigns.resume(campaign_id, actor=actor.actor_id))

    async def cancel_campaign(
        self, campaign_id: int, dto: ReasonRequest, *, actor: ActorContext
    ) -> CampaignResponse:
        existing = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.cancel",
                required_permission=f"{existing.area}.write",
                allow_agent=False,
            ),
        )
        return _to_campaign_dto(await self._campaigns.cancel(campaign_id, reason=dto.reason))

    async def draft_with_ai(
        self,
        campaign_id: int,
        dto: AIDraftCampaignRequest,
        *,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> AIDraftCampaignResponse:
        """Delegates AI drafting to decoupled apps/agent-service behind pre & post guardrails."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        lock_key = f"campaign-ai-draft:{campaign_id}"
        estimated_tokens = len(dto.prospects) * max(1, len(campaign.steps)) * 600

        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.ai_draft",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
                max_batch_size=25,
            ),
            batch_size=len(dto.prospects),
            estimated_tokens=estimated_tokens,
            lock_key=lock_key,
        )

        req_trace = trace_id or uuid.uuid4().hex
        try:
            agent_req = DraftSequenceRequest(
                trace_id=req_trace,
                campaign_id=campaign_id,
                character=dto.character,
                brief=CampaignBriefDTO(
                    topic=dto.topic,
                    ask=dto.ask,
                    sender_name=campaign.sender_name,
                    audience=campaign.audience,
                    steps_count=max(1, len(campaign.steps)),
                    about_us=dto.about_us,
                    verified_claims=dto.verified_claims,
                ),
                prospects=dto.prospects,
            )
            agent_resp = await self._agent.draft_sequence(agent_req)
            self._guards.record_tokens(agent_resp.tokens_used)

            # Post-flight controller guardrails (DNC list + placeholder checks)
            suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
            recipient_emails = {p.recipient_id: p.email for p in dto.prospects}
            verified_drafts = self._guards.check_outreach_drafts(
                drafts=agent_resp.drafts,
                recipient_emails=recipient_emails,
                suppressed_emails=suppressed_emails,
                suppressed_domains=suppressed_domains,
                strict=dto.strict_guardrails,
            )

            grouped: dict[int, list[dict]] = defaultdict(list)
            for d in verified_drafts:
                grouped[d.recipient_id].append(d.model_dump())

            saved = await self._campaigns.save_ai_drafts(
                campaign_id, dict(grouped), written_by=f"agent:{dto.character}"
            )
            return AIDraftCampaignResponse(
                campaign_id=campaign_id,
                trace_id=req_trace,
                saved_recipients=saved,
                tokens_used=agent_resp.tokens_used,
                model=agent_resp.model,
                drafts=verified_drafts,
                jelly=agent_resp.jelly,
            )
        finally:
            self._guards.release_lock(lock_key)

    async def rewrite_draft(
        self,
        campaign_id: int,
        dto: AIRewriteDraftRequest,
        *,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> RewriteEmailResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.ai_rewrite",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
            ),
            estimated_tokens=800,
        )
        resp = await self._agent.rewrite_email(
            RewriteEmailRequest(
                trace_id=trace_id or uuid.uuid4().hex,
                character=dto.character,
                subject=dto.subject,
                body=dto.body,
                instruction=dto.instruction,
                verified_claims=dto.verified_claims,
            )
        )
        self._guards.record_tokens(resp.tokens_used)
        return resp

    async def list_characters(self) -> list[CharacterInfo]:
        return await self._agent.list_characters()

    async def list_suppressions(self, *, actor: ActorContext, limit: int = 500) -> list[SuppressionResponse]:
        if not (actor.can("sales.read") or actor.can("fundraising.read")):
            raise ForbiddenError("Requires sales.read or fundraising.read.")
        items = await self._suppressions.list_active(limit=limit)
        return [
            SuppressionResponse(
                id=s.id or 0,
                scope=s.scope,
                value=s.value,
                reason=s.reason,
                is_active=s.is_active,
                created_at=s.created_at,
            )
            for s in items
        ]

    async def add_suppression(
        self, dto: CreateSuppressionRequest, *, actor: ActorContext
    ) -> SuppressionResponse:
        perm = "sales.write" if actor.can("sales.write") else "fundraising.write"
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="suppressions.add",
                required_permission=perm,
                allow_agent=True,
            ),
        )
        created = await self._suppressions.add_suppression(
            scope=dto.scope, value=dto.value, reason=dto.reason
        )
        return SuppressionResponse(
            id=created.id or 0,
            scope=created.scope,
            value=created.value,
            reason=created.reason,
            is_active=created.is_active,
            created_at=created.created_at,
        )

    async def lift_suppression(
        self, suppression_id: int, dto: ReasonRequest, *, actor: ActorContext
    ) -> SuppressionResponse:
        """HUMAN-ONLY action — AI agents cannot remove addresses from Do-Not-Contact."""
        perm = "sales.approve" if actor.can("sales.approve") else "fundraising.approve"
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="suppressions.lift",
                required_permission=perm,
                allow_agent=False,
            ),
        )
        lifted = await self._suppressions.lift_suppression(
            suppression_id, reason=dto.reason, actor=actor.actor_id
        )
        return SuppressionResponse(
            id=lifted.id or 0,
            scope=lifted.scope,
            value=lifted.value,
            reason=lifted.reason,
            is_active=lifted.is_active,
            created_at=lifted.created_at,
        )

    async def list_sending_policies(self, *, actor: ActorContext) -> list[SendingPolicyResponse]:
        if not (actor.can("sales.read") or actor.can("fundraising.read")):
            raise ForbiddenError("Requires sales.read or fundraising.read.")
        items = await self._policies.list_all()
        return [
            SendingPolicyResponse(
                area=p.area,
                mode=p.mode,
                new_people_a_day=p.new_people_a_day,
                reason=p.reason,
                changed_by=p.changed_by,
                changed_at=p.changed_at,
            )
            for p in items
        ]

    async def update_sending_policy(
        self, area: str, dto: UpdateSendingPolicyRequest, *, actor: ActorContext
    ) -> SendingPolicyResponse:
        """HUMAN-ONLY action — AI agents cannot relax sending policies."""
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="sending_policies.update",
                required_permission=f"{area}.approve",
                allow_agent=False,
            ),
        )
        updated = await self._policies.update_policy(
            area=area,
            mode=dto.mode,
            new_people_a_day=dto.new_people_a_day,
            reason=dto.reason,
            actor=actor.actor_id,
        )
        return SendingPolicyResponse(
            area=updated.area,
            mode=updated.mode,
            new_people_a_day=updated.new_people_a_day,
            reason=updated.reason,
            changed_by=updated.changed_by,
            changed_at=updated.changed_at,
        )

    async def import_excel(
        self,
        campaign_id: int,
        *,
        filename: str,
        content: bytes,
        actor: ActorContext,
    ) -> ExcelImportResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.import_excel",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
                max_batch_size=1000,
            ),
        )
        result = await self._tracking.import_excel(
            campaign_id, filename=filename, content=content
        )
        return ExcelImportResponse(**result)

    async def dispatch_campaign(
        self,
        campaign_id: int,
        dto: DispatchCampaignRequest,
        *,
        actor: ActorContext,
    ) -> DispatchCampaignResponse:
        """HUMAN-ONLY Gmail dispatch — AI agents are hard-blocked at the controller boundary."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.dispatch_gmail",
                required_permission=f"{campaign.area}.approve",
                allow_agent=False,
                max_batch_size=50,
            ),
            batch_size=dto.limit,
        )
        result = await self._tracking.dispatch_campaign(
            campaign_id, actor=actor.actor_id, limit=dto.limit, dry_run=dto.dry_run
        )
        return DispatchCampaignResponse(**result)

    async def enqueue_dispatch_campaign(
        self,
        campaign_id: int,
        dto: DispatchCampaignRequest,
        *,
        actor: ActorContext,
        idempotency_key: str | None = None,
    ) -> tuple[DispatchCampaignResponse, str]:
        """HUMAN-ONLY async dispatch enqueue (returns 202 Accepted + outbox dedupe key)."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.dispatch_gmail",
                required_permission=f"{campaign.area}.approve",
                allow_agent=False,
                max_batch_size=50,
            ),
            batch_size=dto.limit,
        )
        job, dedupe_key = await self._tracking.enqueue_dispatch(
            campaign_id,
            actor=actor.actor_id,
            limit=dto.limit,
            dry_run=dto.dry_run,
            idempotency_key=idempotency_key,
        )
        return (
            DispatchCampaignResponse(
                job_id=job.id,
                status=job.status,
                campaign_id=job.campaign_id,
                dry_run=job.dry_run,
                provider=job.provider,
                attempted=job.attempted,
                sent=job.sent,
                failed=job.failed,
                ambiguous=job.ambiguous,
                skipped_suppressed=job.skipped_suppressed,
                error_detail=job.error_detail,
                results=job.results,
                created_at=job.created_at,
                finished_at=job.finished_at,
            ),
            dedupe_key,
        )

    async def get_dispatch_job(
        self, campaign_id: int, job_id: int, *, actor: ActorContext
    ) -> DispatchCampaignResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.read_dispatch_job",
                required_permission=f"{campaign.area}.read",
                allow_agent=True,
            ),
        )
        job = await self._tracking.get_dispatch_job(campaign_id, job_id)
        return DispatchCampaignResponse(
            job_id=job.id,
            status=job.status,
            campaign_id=job.campaign_id,
            dry_run=job.dry_run,
            provider=job.provider,
            attempted=job.attempted,
            sent=job.sent,
            failed=job.failed,
            ambiguous=job.ambiguous,
            skipped_suppressed=job.skipped_suppressed,
            error_detail=job.error_detail,
            results=job.results,
            created_at=job.created_at,
            finished_at=job.finished_at,
        )

    async def list_dispatch_jobs(
        self, campaign_id: int, *, actor: ActorContext, limit: int = 20
    ) -> list[DispatchCampaignResponse]:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.list_dispatch_jobs",
                required_permission=f"{campaign.area}.read",
                allow_agent=True,
            ),
        )
        jobs = await self._tracking.list_dispatch_jobs(campaign_id, limit=limit)
        return [
            DispatchCampaignResponse(
                job_id=j.id,
                status=j.status,
                campaign_id=j.campaign_id,
                dry_run=j.dry_run,
                provider=j.provider,
                attempted=j.attempted,
                sent=j.sent,
                failed=j.failed,
                ambiguous=j.ambiguous,
                skipped_suppressed=j.skipped_suppressed,
                error_detail=j.error_detail,
                results=j.results,
                created_at=j.created_at,
                finished_at=j.finished_at,
            )
            for j in jobs
        ]

    async def send_test_email(
        self, campaign_id: int, *, recipient_id: int, actor: ActorContext
    ) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.send_test",
                required_permission=f"{campaign.area}.write",
                allow_agent=False,
            ),
        )
        return await self._tracking.send_test_email(campaign_id, recipient_id=recipient_id)

    async def list_sent_history(
        self,
        *,
        actor: ActorContext,
        search: str | None = None,
        status: str | None = None,
        days: int | None = None,
        limit: int = 200,
    ) -> dict:
        if not (actor.can("sales.read") or actor.can("fundraising.read")):
            raise ForbiddenError("Requires sales.read or fundraising.read.")
        return await self._tracking.list_sent_history(
            search=search, status=status, days=days, limit=limit
        )

    async def scrape_direct_urls(
        self,
        *,
        urls: list[str],
        audience: str,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> dict:
        area = "fundraising" if audience == "investors" else "sales"
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.scrape_direct_urls",
                required_permission=f"{area}.write",
                allow_agent=True,
                max_batch_size=25,
            ),
            batch_size=len(urls),
        )
        req = ScrapeDiscoverRequest(
            trace_id=trace_id or uuid.uuid4().hex,
            query="direct url scrape",
            audience=audience,  # type: ignore[arg-type]
            geography="",
            max_results=len(urls),
            seed_urls=urls,
            character="atlas" if audience == "investors" else "scout",
        )
        res = await self._agent.discover_prospects(req)
        return {
            "sites_scanned": res.sites_scanned,
            "discovered": len(res.prospects),
            "prospects": [p.model_dump() for p in res.prospects],
            "skipped_sites": res.skipped_sites,
        }

    async def enrich_recipient_domains(
        self,
        campaign_id: int,
        *,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> dict:
        """Auto-enrich uploaded Excel/CSV recipients by scraping their email domain websites."""
        from urllib.parse import urlparse

        freemail = {
            "gmail.com",
            "googlemail.com",
            "yahoo.com",
            "yahoo.co.in",
            "outlook.com",
            "hotmail.com",
            "live.com",
            "icloud.com",
            "proton.me",
            "protonmail.com",
            "rediffmail.com",
        }
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.enrich_domains",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
                max_batch_size=25,
            ),
        )
        records = await self._tracking.list_tracking_records(campaign_id)
        by_domain: dict[str, list] = {}
        skipped_freemail = 0
        for rec in records:
            dom = rec.email.partition("@")[2].strip().lower()
            if not dom or dom in freemail:
                skipped_freemail += 1
                continue
            by_domain.setdefault(dom, []).append(rec)

        target_domains = list(by_domain.keys())[:25]
        if not target_domains:
            return {
                "campaign_id": campaign_id,
                "domains_scanned": 0,
                "recipients_enriched": 0,
                "skipped_freemail": skipped_freemail,
                "skipped_sites": [],
            }

        req = ScrapeDiscoverRequest(
            trace_id=trace_id or uuid.uuid4().hex,
            query="email domain enrichment",
            audience=campaign.audience,
            geography="",
            max_results=len(target_domains),
            seed_urls=[f"https://{d}" for d in target_domains],
            character="atlas" if campaign.audience == "investors" else "scout",
        )
        res = await self._agent.discover_prospects(req)

        facts_by_domain: dict[str, str] = {}
        for prospect in res.prospects:
            host = (urlparse(prospect.website or "").hostname or "").lower().removeprefix("www.")
            if not host and "@" in (prospect.email or ""):
                host = prospect.email.partition("@")[2].strip().lower()
            quotes = [f.quote.strip() for f in (prospect.facts or []) if f.quote.strip()][:3]
            if host and quotes:
                facts_by_domain[host] = " | ".join(quotes)

        enriched = 0
        for dom, recs in by_domain.items():
            summary = facts_by_domain.get(dom)
            if not summary:
                continue
            for rec in recs:
                existing_note = (rec.note or "").strip()
                if summary in existing_note:
                    continue
                merged = f"{existing_note}\n\n[Website facts]: {summary}" if existing_note else f"[Website facts]: {summary}"
                if hasattr(self._tracking, "update_recipient_note"):
                    await self._tracking.update_recipient_note(
                        campaign_id=campaign_id,
                        recipient_id=rec.recipient_id,
                        note=merged,
                        note_by="domain_enrichment",
                    )
                    enriched += 1

        return {
            "campaign_id": campaign_id,
            "domains_scanned": res.sites_scanned,
            "recipients_enriched": enriched,
            "skipped_freemail": skipped_freemail,
            "skipped_sites": res.skipped_sites,
        }

    async def sync_replies(
        self,
        campaign_id: int,
        *,
        days: int = 30,
        actor: ActorContext,
    ) -> SyncRepliesResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.sync_replies",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
            ),
        )
        result = await self._tracking.sync_replies(campaign_id, days=days)
        return SyncRepliesResponse(**result)

    async def record_revert(
        self,
        campaign_id: int,
        dto: RecordRevertRequest,
        *,
        actor: ActorContext,
    ) -> RecordRevertResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.record_revert",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
            ),
        )
        res = await self._tracking.record_manual_revert(
            campaign_id,
            recipient_id=dto.recipient_id,
            reply_text=dto.reply_text,
            reply_class=dto.reply_class,
        )
        return RecordRevertResponse(**res)

    async def get_analytics(
        self,
        campaign_id: int,
        *,
        actor: ActorContext,
    ) -> CampaignAnalyticsResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        if not actor.can(f"{campaign.area}.read"):
            raise ForbiddenError(f"Missing '{campaign.area}.read' permission.")
        data = await self._tracking.get_analytics(campaign_id)
        return CampaignAnalyticsResponse(
            campaign_id=data["campaign_id"],
            campaign_name=data["campaign_name"],
            state=data["state"],
            summary=data["summary"],
            daily_series=data["daily_series"],
            funnel=data["funnel"],
            reply_breakdown=data["reply_breakdown"],
            emails=[
                EmailTrackingRowDTO(
                    recipient_id=e.recipient_id,
                    message_id=e.message_id,
                    full_name=e.full_name,
                    email=e.email,
                    organization=e.organization,
                    role=e.role,
                    step=e.step,
                    subject=e.subject,
                    body_preview=e.body_preview,
                    body_text=e.body_text,
                    note=e.note,
                    is_approved=e.is_approved,
                    approved_by=e.approved_by,
                    approved_at=e.approved_at,
                    status=e.status,
                    sent_at=e.sent_at,
                    provider=e.provider,
                    provider_message_id=e.provider_message_id,
                    thread_id=e.thread_id,
                    reverted=e.reverted,
                    reply_class=e.reply_class,
                    replied_at=e.replied_at,
                    reply_snippet=e.reply_snippet,
                    error_detail=e.error_detail,
                )
                for e in data["emails"]
            ],
        )

    async def personalize_saved_recipients(
        self,
        campaign_id: int,
        dto: AIPersonalizeCampaignRequest,
        *,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> AIPersonalizeCampaignResponse:
        """Reads all saved recipients (from Excel OR web scrape) and asks decoupled agent-service to personalize every email."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        records = await self._tracking.list_tracking_records(campaign_id)
        queued = [r for r in records if r.status == "queued"]
        if dto.recipient_ids:
            wanted = set(dto.recipient_ids)
            queued = [r for r in queued if r.recipient_id in wanted]
        queued = queued[: dto.max_recipients]
        if not queued:
            raise ValidationError("No queued recipients found to personalize. Upload an Excel/CSV sheet or scrape prospects first.")

        lock_key = f"campaign-ai-personalize:{campaign_id}"
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.ai_personalize",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
                max_batch_size=25,
            ),
            batch_size=len(queued),
            estimated_tokens=len(queued) * 600,
            lock_key=lock_key,
        )

        req_trace = trace_id or uuid.uuid4().hex
        try:
            prospects = [
                ProspectContextDTO(
                    recipient_id=r.recipient_id,
                    full_name=r.full_name,
                    role=r.role,
                    organization=r.organization,
                    email=r.email,
                    note=r.note,
                )
                for r in queued
            ]
            brief_topic = dto.topic or (campaign.steps[0].subject if campaign.steps and campaign.steps[0].subject else campaign.name)
            brief_ask = dto.ask or "15-minute introductory call"

            agent_resp = await self._agent.draft_sequence(
                DraftSequenceRequest(
                    trace_id=req_trace,
                    campaign_id=campaign_id,
                    character=dto.character,
                    brief=CampaignBriefDTO(
                        topic=brief_topic,
                        ask=brief_ask,
                        sender_name=campaign.sender_name,
                        audience=campaign.audience,
                        steps_count=1,
                        about_us=dto.about_us,
                        verified_claims=dto.verified_claims,
                    ),
                    prospects=prospects,
                )
            )
            self._guards.record_tokens(agent_resp.tokens_used)

            suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
            recipient_emails = {p.recipient_id: p.email for p in prospects}
            checked = self._guards.check_outreach_drafts(
                drafts=agent_resp.drafts,
                recipient_emails=recipient_emails,
                suppressed_emails=suppressed_emails,
                suppressed_domains=suppressed_domains,
                strict=False,
            )

            personalized = 0
            flagged = 0
            for d in checked:
                if not d.passed_guardrails:
                    flagged += 1
                problem = "; ".join(i.detail for i in d.issues if i.severity == "block") or None
                await self._tracking.update_recipient_email(
                    campaign_id=campaign_id,
                    recipient_id=d.recipient_id,
                    subject=d.subject or brief_topic,
                    body_text=d.body,
                    written_by=f"agent:{dto.character}",
                    problem=problem,
                )
                personalized += 1

            return AIPersonalizeCampaignResponse(
                campaign_id=campaign_id,
                trace_id=req_trace,
                personalized=personalized,
                flagged=flagged,
                tokens_used=agent_resp.tokens_used,
                model=agent_resp.model,
                jelly=agent_resp.jelly,
            )
        finally:
            self._guards.release_lock(lock_key)

    async def scrape_and_fill(
        self,
        campaign_id: int,
        dto: AIScrapeCampaignRequest,
        *,
        actor: ActorContext,
        trace_id: str | None = None,
    ) -> AIScrapeCampaignResponse:
        """Calls decoupled agent-service to scrape VCs/fundraisers/B2B websites, saves them into the campaign sheet, and optionally AI-personalizes every email."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        lock_key = f"campaign-ai-scrape:{campaign_id}"
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.ai_scrape",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
                max_batch_size=25,
            ),
            batch_size=dto.max_results,
            lock_key=lock_key,
        )

        req_trace = trace_id or uuid.uuid4().hex
        try:
            scraped = await self._agent.discover_prospects(
                ScrapeDiscoverRequest(
                    trace_id=req_trace,
                    query=dto.query,
                    audience=campaign.audience,
                    geography=dto.geography,
                    max_results=dto.max_results,
                    seed_urls=dto.seed_urls,
                    character=dto.character,
                )
            )
            rows = [
                ParsedRecipientRow(
                    row_number=idx,
                    email=p.email,
                    full_name=p.full_name,
                    organization=p.organization,
                    role=p.role,
                    note=p.note,
                    extra={"website": p.website},
                )
                for idx, p in enumerate(scraped.prospects, start=1)
            ]
            stats = (
                await self._tracking.import_parsed_rows(campaign_id, rows)
                if rows
                else {"imported": 0, "skipped_duplicate": 0, "blocked_suppressed": 0}
            )
        finally:
            self._guards.release_lock(lock_key)

        personalized = 0
        jelly = scraped.jelly
        if dto.auto_personalize and stats["imported"] > 0:
            pers = await self.personalize_saved_recipients(
                campaign_id,
                AIPersonalizeCampaignRequest(
                    character=dto.character,
                    topic=dto.topic,
                    ask=dto.ask,
                    max_recipients=min(25, stats["imported"]),
                ),
                actor=actor,
                trace_id=req_trace,
            )
            personalized = pers.personalized
            jelly = pers.jelly

        return AIScrapeCampaignResponse(
            campaign_id=campaign_id,
            trace_id=req_trace,
            sites_scanned=scraped.sites_scanned,
            discovered=len(scraped.prospects),
            imported=stats["imported"],
            skipped_duplicate=stats["skipped_duplicate"],
            blocked_suppressed=stats["blocked_suppressed"],
            personalized=personalized,
            skipped_sites=scraped.skipped_sites,
            jelly=jelly,
        )

    async def update_recipient_email(
        self,
        campaign_id: int,
        recipient_id: int,
        dto: UpdateRecipientEmailRequest,
        *,
        actor: ActorContext,
    ) -> UpdateRecipientEmailResponse:
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.edit_email",
                required_permission=f"{campaign.area}.write",
                allow_agent=True,
            ),
        )
        await self._tracking.update_recipient_email(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            subject=dto.subject,
            body_text=dto.body_text,
            written_by=actor.actor_id,
            problem=None,
        )
        return UpdateRecipientEmailResponse(
            campaign_id=campaign_id, recipient_id=recipient_id, updated=True
        )

    async def approve_recipient_email(
        self,
        campaign_id: int,
        recipient_id: int,
        *,
        actor: ActorContext,
    ) -> ApproveRecipientEmailResponse:
        """HUMAN-ONLY action — bind SHA-256 content approval to a single recipient draft."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.approve_email",
                required_permission=f"{campaign.area}.approve",
                allow_agent=False,
            ),
        )
        res = await self._tracking.approve_recipient_email(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            approver=actor.actor_id,
        )
        return ApproveRecipientEmailResponse(**res)

    async def delete_recipient(
        self,
        campaign_id: int,
        recipient_id: int,
        *,
        actor: ActorContext,
    ) -> DeleteRecipientResponse:
        """HUMAN-ONLY destructive action: delete one unsent recipient row."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.delete_recipient",
                required_permission=f"{campaign.area}.write",
                allow_agent=False,
            ),
        )
        res = await self._tracking.delete_recipient(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
        )
        return DeleteRecipientResponse(**res)

    async def clear_unsent_recipients(
        self,
        campaign_id: int,
        *,
        actor: ActorContext,
    ) -> ClearUnsentRecipientsResponse:
        """HUMAN-ONLY destructive action: remove all unsent recipients (keeps sent audit rows)."""
        campaign = await self._campaigns.get_campaign(campaign_id)
        self._guards.check_pre(
            actor=actor,
            policy=ActionPolicy(
                action="campaigns.clear_unsent_recipients",
                required_permission=f"{campaign.area}.write",
                allow_agent=False,
            ),
        )
        res = await self._tracking.clear_unsent_recipients(campaign_id=campaign_id)
        return ClearUnsentRecipientsResponse(**res)
