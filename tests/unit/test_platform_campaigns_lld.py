"""Clean Architecture, Excel Import, Gmail Tracking & Controller Guardrails unit tests (ZERO DB required)."""

from __future__ import annotations

import io
from datetime import datetime

import httpx
import pytest
from openpyxl import Workbook

from apps.agent_service.main import create_agent_app
from packages.contracts.outreach import ProspectContextDTO
from src.platform.clients.agent_client import CircuitBreaker, HttpAgentServiceClient
from src.platform.clients.mail_sender import DryRunMailSenderAdapter, InboundReplyRecord
from src.platform.errors import (
    BudgetExceededError,
    ConflictError,
    ExternalServiceError,
    ForbiddenError,
    GuardrailViolationError,
)
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    EmailTrackingRecord,
    SendingPolicyEntity,
    SuppressionEntity,
)
from src.platform.modules.campaigns.schemas import (
    AIDraftCampaignRequest,
    AIPersonalizeCampaignRequest,
    AIScrapeCampaignRequest,
    CreateCampaignRequest,
    CreateSuppressionRequest,
    DispatchCampaignRequest,
    ReasonRequest,
    StepDTO,
    UpdateSendingPolicyRequest,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)
from src.platform.utils.domain import normalize_domain
from src.platform.utils.excel_parser import ParsedRecipientRow, render_template_text


class InMemoryCampaignRepository:
    def __init__(self) -> None:
        self._seq = 0
        self._items: dict[int, CampaignEntity] = {}
        self.saved_drafts: dict[int, dict[int, list[dict]]] = {}

    async def list_campaigns(self, *, audiences: list[AudienceType], limit: int = 50, offset: int = 0):
        rows = [c for c in self._items.values() if c.audience in audiences]
        return rows[offset : offset + limit], len(rows)

    async def get_by_id(self, campaign_id: int) -> CampaignEntity | None:
        return self._items.get(campaign_id)

    async def save(self, entity: CampaignEntity) -> CampaignEntity:
        if entity.id is None:
            self._seq += 1
            entity.id = self._seq
        self._items[entity.id] = entity
        return entity

    async def save_recipient_drafts(self, campaign_id: int, drafts_by_recipient: dict[int, list[dict]], *, written_by: str) -> int:
        self.saved_drafts[campaign_id] = drafts_by_recipient
        return len(drafts_by_recipient)


class InMemorySuppressionRepository:
    def __init__(self) -> None:
        self._seq = 0
        self._items: dict[int, SuppressionEntity] = {}

    async def list_active(self, *, limit: int = 500) -> list[SuppressionEntity]:
        return [s for s in self._items.values() if s.is_active][:limit]

    async def get_active_sets(self) -> tuple[set[str], set[str]]:
        emails = {s.value.lower() for s in self._items.values() if s.is_active and s.scope == "email"}
        domains = {s.value.lower() for s in self._items.values() if s.is_active and s.scope == "domain"}
        return emails, domains

    async def add(self, entity: SuppressionEntity) -> SuppressionEntity:
        self._seq += 1
        entity.id = self._seq
        entity.value = entity.value.strip().lower()
        self._items[entity.id] = entity
        return entity

    async def lift(self, suppression_id: int, *, reason: str, actor: str) -> SuppressionEntity | None:
        item = self._items.get(suppression_id)
        if not item:
            return None
        item.is_active = False
        return item


class InMemoryPolicyRepository:
    def __init__(self) -> None:
        self._items: dict[str, SendingPolicyEntity] = {}

    async def list_all(self) -> list[SendingPolicyEntity]:
        return list(self._items.values())

    async def get_by_area(self, area: str) -> SendingPolicyEntity | None:
        return self._items.get(area)

    async def upsert(self, entity: SendingPolicyEntity) -> SendingPolicyEntity:
        self._items[entity.area] = entity
        return entity


class InMemoryTrackingRepository:
    def __init__(self) -> None:
        self._seq = 0
        self._records: dict[int, list[EmailTrackingRecord]] = {}

    async def import_recipients(
        self,
        campaign: CampaignEntity,
        rows: list[ParsedRecipientRow],
        *,
        suppressed_emails: set[str],
        suppressed_domains: set[str],
    ) -> dict[str, int]:
        bucket = self._records.setdefault(campaign.id or 0, [])
        existing_emails = {r.email for r in bucket}
        step1 = campaign.steps[0]
        imported = skipped = blocked = 0
        for row in rows:
            domain = normalize_domain(row.email.partition("@")[2])
            if row.email in suppressed_emails or (domain and domain in suppressed_domains):
                blocked += 1
                continue
            if row.email in existing_emails:
                skipped += 1
                continue
            existing_emails.add(row.email)
            self._seq += 1
            subject = render_template_text(
                row.subject or step1.subject or campaign.name,
                full_name=row.full_name,
                organization=row.organization,
                role=row.role,
                note=row.note,
                sender_name=campaign.sender_name,
            )
            body = render_template_text(
                row.body or step1.body,
                full_name=row.full_name,
                organization=row.organization,
                role=row.role,
                note=row.note,
                sender_name=campaign.sender_name,
            )
            bucket.append(
                EmailTrackingRecord(
                    recipient_id=self._seq,
                    message_id=self._seq,
                    full_name=row.full_name,
                    email=row.email,
                    organization=row.organization,
                    role=row.role,
                    step=1,
                    subject=subject,
                    body_preview=body[:180],
                    body_text=body,
                    note=row.note,
                    status="queued",
                )
            )
            imported += 1
        return {"imported": imported, "skipped_duplicate": skipped, "blocked_suppressed": blocked}

    async def list_pending_dispatches(self, campaign: CampaignEntity, *, limit: int) -> list[dict]:
        bucket = self._records.get(campaign.id or 0, [])
        return [
            {
                "message_id": r.message_id,
                "recipient_id": r.recipient_id,
                "recipient_address": r.email,
                "subject": r.subject,
                "body_text": r.body_preview,
                "step": r.step,
            }
            for r in bucket
            if r.status == "queued"
        ][:limit]

    async def record_dispatch_result(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        message_id: int,
        recipient_address: str,
        step: int,
        approver: str,
        content_sha256: str,
        provider: str,
        provider_message_id: str | None,
        thread_id: str | None,
        rfc_message_id: str | None,
        success: bool,
        error_detail: str | None = None,
    ) -> None:
        for r in self._records.get(campaign_id, []):
            if r.recipient_id == recipient_id:
                r.status = "sent" if success else "failed"
                r.sent_at = datetime(2026, 12, 27, 10, 0, 0) if success else None
                r.provider = provider
                r.provider_message_id = provider_message_id
                r.thread_id = thread_id
                r.error_detail = error_detail

    async def list_sent_threads(self, campaign_id: int) -> dict[str, dict]:
        return {
            r.thread_id: {"recipient_id": r.recipient_id, "message_id": r.message_id, "email": r.email}
            for r in self._records.get(campaign_id, [])
            if r.thread_id and r.status in {"sent", "reverted"}
        }

    async def record_revert(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        audience: AudienceType,
        reply_class: str,
        reply_text: str,
        replied_at: datetime,
    ) -> None:
        for r in self._records.get(campaign_id, []):
            if r.recipient_id == recipient_id:
                r.status = "reverted"
                r.reverted = True
                r.reply_class = reply_class
                r.replied_at = replied_at
                r.reply_snippet = reply_text[:500]

    async def list_tracking_records(self, campaign_id: int) -> list[EmailTrackingRecord]:
        return list(self._records.get(campaign_id, []))

    async def update_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        subject: str,
        body_text: str,
        written_by: str,
        problem: str | None = None,
    ) -> bool:
        for r in self._records.get(campaign_id, []):
            if r.recipient_id == recipient_id:
                r.subject = subject
                r.body_text = body_text
                r.body_preview = body_text[:180]
                return True
        return False


def _build_controller(*, daily_token_limit: int = 500_000, mail_sender: DryRunMailSenderAdapter | None = None):
    agent_app = create_agent_app(service_token="test-token")
    client = HttpAgentServiceClient(
        base_url="http://agent-service",
        service_token="test-token",
        transport=httpx.ASGITransport(app=agent_app),
    )
    camp_repo = InMemoryCampaignRepository()
    supp_repo = InMemorySuppressionRepository()
    pol_repo = InMemoryPolicyRepository()
    track_repo = InMemoryTrackingRepository()
    campaigns_svc = CampaignService(camp_repo)
    supp_svc = SuppressionService(supp_repo)
    sender = mail_sender or DryRunMailSenderAdapter()
    tracking_svc = CampaignTrackingService(
        campaigns=campaigns_svc,
        tracking_repo=track_repo,
        suppressions=supp_svc,
        mail_sender=sender,
    )
    ctrl = CampaignController(
        campaigns=campaigns_svc,
        tracking=tracking_svc,
        suppressions=supp_svc,
        policies=SendingPolicyService(pol_repo),
        agent_client=client,
        guards=AgentGuardrailPipeline(daily_token_limit=daily_token_limit),
    )
    return ctrl, camp_repo, supp_repo, sender


HUMAN_FOUNDER = ActorContext(
    actor_id="founder@aerora.in",
    kind="human",
    permissions=frozenset({"sales.read", "sales.write", "sales.approve", "fundraising.read", "fundraising.write", "fundraising.approve"}),
)
AI_SCOUT = ActorContext(
    actor_id="founder@aerora.in",
    kind="agent",
    agent_id="scout",
    on_behalf_of="founder@aerora.in",
    permissions=frozenset({"sales.read", "sales.write", "sales.approve"}),
)


def _make_excel_bytes(rows: list[list[str]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_campaign_lifecycle_and_agent_guardrail_blocks_approve():
    ctrl, _, _, _ = _build_controller()

    created = await ctrl.create_campaign(
        CreateCampaignRequest(
            name="Drone Coating Outreach",
            audience="customers",
            sender_name="Rudresh",
            steps=[StepDTO(position=1, wait_days=0, subject="Prototype demo", body="Hello {{name}} at {{company}}.")],
        ),
        actor=AI_SCOUT,
    )
    assert created.state == "draft"
    assert created.created_by == "agent:scout"

    submitted = await ctrl.submit_for_approval(created.id, actor=AI_SCOUT)
    assert submitted.state == "pending_approval"

    with pytest.raises(ForbiddenError, match="prohibited from executing human-only action"):
        await ctrl.approve_and_start(created.id, actor=AI_SCOUT)

    active = await ctrl.approve_and_start(created.id, actor=HUMAN_FOUNDER)
    assert active.state == "active"
    assert active.approved_by == "founder@aerora.in"

    paused = await ctrl.pause_campaign(created.id, ReasonRequest(reason="Adjusting copy"), actor=HUMAN_FOUNDER)
    assert paused.state == "paused"
    resumed = await ctrl.resume_campaign(created.id, actor=HUMAN_FOUNDER)
    assert resumed.state == "active"
    with pytest.raises(ConflictError):
        await ctrl.submit_for_approval(created.id, actor=HUMAN_FOUNDER)


@pytest.mark.asyncio
async def test_excel_import_gmail_dispatch_revert_sync_and_recharts_analytics():
    canned: list[InboundReplyRecord] = []
    mail_sender = DryRunMailSenderAdapter(canned_replies=canned)
    ctrl, _, supp_repo, _ = _build_controller(mail_sender=mail_sender)

    created = await ctrl.create_campaign(
        CreateCampaignRequest(
            name="Q1 Excel Campaign",
            audience="customers",
            sender_name="Rudresh",
            steps=[
                StepDTO(
                    position=1,
                    wait_days=0,
                    subject="Prototype overview for {{company}}",
                    body="Hi {{name}}, {{note}} — reaching out from {{sender}}.",
                )
            ],
        ),
        actor=HUMAN_FOUNDER,
    )
    await ctrl.add_suppression(
        CreateSuppressionRequest(scope="domain", value="blocked.com", reason="Do not email"),
        actor=HUMAN_FOUNDER,
    )

    xlsx = _make_excel_bytes(
        [
            ["Email", "Full Name", "Company", "Role", "Note"],
            ["ananya@apexinfra.in", "Ananya Rao", "Apex Infra", "VP Ops", "Saw your bridge project"],
            ["rohit@skyworks.in", "Rohit Mehta", "Skyworks", "CTO", "Following up on UAV testing"],
            ["ceo@blocked.com", "Blocked CEO", "Blocked Corp", "CEO", ""],
            ["not-an-email", "Bad Row", "Nowhere", "", ""],
            ["ananya@apexinfra.in", "Duplicate Ananya", "Apex Infra", "", ""],
        ]
    )

    imp = await ctrl.import_excel(
        created.id, filename="leads.xlsx", content=xlsx, actor=HUMAN_FOUNDER
    )
    assert imp.imported == 2
    assert imp.blocked_suppressed == 1
    assert imp.invalid_count == 1
    assert imp.skipped_duplicate == 1

    # AI agent is hard-blocked from dispatching Gmail emails
    with pytest.raises(ForbiddenError, match="human-only action"):
        await ctrl.dispatch_campaign(created.id, DispatchCampaignRequest(limit=10, dry_run=False), actor=AI_SCOUT)

    # Human must submit & approve campaign before live dispatch (HITL gate)
    with pytest.raises(ConflictError):
        await ctrl.dispatch_campaign(
            created.id, DispatchCampaignRequest(limit=10, dry_run=False), actor=HUMAN_FOUNDER
        )
    await ctrl.submit_for_approval(created.id, actor=HUMAN_FOUNDER)
    await ctrl.approve_and_start(created.id, actor=HUMAN_FOUNDER)

    # Human dispatches via injected mail_sender
    dispatched = await ctrl.dispatch_campaign(
        created.id, DispatchCampaignRequest(limit=10, dry_run=False), actor=HUMAN_FOUNDER
    )
    assert dispatched.sent == 2
    assert dispatched.failed == 0
    assert len(mail_sender.sent_log) == 2
    assert "Apex Infra" in mail_sender.sent_log[0]["subject"]

    # Simulate Gmail reverts on both threads (1 interested, 1 unsubscribe)
    t1 = dispatched.results[0]["thread_id"]
    t2 = dispatched.results[1]["thread_id"]
    canned.extend(
        [
            InboundReplyRecord(
                provider_message_id="g-reply-1",
                thread_id=t1,
                sender="ananya@apexinfra.in",
                subject="Re: Prototype overview",
                text="Sounds good, happy to chat and schedule a demo next Tuesday!",
                received_at=datetime(2026, 12, 27, 12, 30, 0),
                reply_class="interested",
            ),
            InboundReplyRecord(
                provider_message_id="g-reply-2",
                thread_id=t2,
                sender="rohit@skyworks.in",
                subject="Re: Prototype overview",
                text="Please unsubscribe and remove me from your list.",
                received_at=datetime(2026, 12, 27, 13, 0, 0),
                reply_class="unsubscribe",
            ),
        ]
    )

    synced = await ctrl.sync_replies(created.id, days=30, actor=HUMAN_FOUNDER)
    assert synced.threads_checked == 2
    assert synced.new_reverts == 2
    assert synced.auto_suppressed == 1

    # Unsubscribed email automatically added to DNC suppression set
    suppressed_emails, _ = await supp_repo.get_active_sets()
    assert "rohit@skyworks.in" in suppressed_emails

    # Verify Recharts analytics payload & per-email tracking
    analytics = await ctrl.get_analytics(created.id, actor=HUMAN_FOUNDER)
    assert analytics.summary.total_recipients == 2
    assert analytics.summary.sent == 2
    assert analytics.summary.reverted == 2
    assert analytics.summary.reply_rate_pct == 100.0
    assert analytics.summary.interested == 1
    assert analytics.summary.unsubscribed == 1
    assert len(analytics.daily_series) == 1
    assert analytics.daily_series[0].sent == 2
    assert analytics.daily_series[0].reverted == 2
    assert len(analytics.emails) == 2
    assert all(e.reverted and e.thread_id for e in analytics.emails)


@pytest.mark.asyncio
async def test_controller_token_budget_and_circuit_breaker():
    ctrl, _, _, _ = _build_controller(daily_token_limit=100)
    created = await ctrl.create_campaign(
        CreateCampaignRequest(
            name="Tiny Budget",
            audience="customers",
            sender_name="Rudresh",
            steps=[StepDTO(position=1, wait_days=0, subject="Hi", body="Body")],
        ),
        actor=HUMAN_FOUNDER,
    )
    with pytest.raises(BudgetExceededError):
        await ctrl.draft_with_ai(
            created.id,
            AIDraftCampaignRequest(
                topic="Topic",
                ask="Ask",
                prospects=[
                    ProspectContextDTO(
                        recipient_id=1,
                        full_name="Alice",
                        organization="Acme",
                        email="alice@acme.com",
                    )
                ],
            ),
            actor=HUMAN_FOUNDER,
        )

    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout_s=60.0)
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.is_open is True
    client = HttpAgentServiceClient(base_url="http://unreachable", breaker=breaker)
    with pytest.raises(ExternalServiceError, match="circuit breaker is open"):
        await client.list_characters()


class _FakeVCFetcher:
    async def search_urls(self, query: str, *, max_results: int) -> list[str]:
        return ["https://orbitalvc.example.org"]

    async def fetch_html(self, url: str) -> tuple[str, str]:
        return (
            url,
            "<html><head><title>Orbital Ventures</title></head><body>"
            "<p>Investing in deep-tech robotics and UAV startups in India.</p>"
            "<a href='mailto:deals@orbitalvc.example.org'>Pitch us</a></body></html>",
        )


@pytest.mark.asyncio
async def test_both_workflows_excel_personalize_and_scrape_vc_auto_fill():
    from apps.agent_service.fx.container import build_agent_container

    agent_app = create_agent_app(container=build_agent_container(fetcher=_FakeVCFetcher()), service_token="t")
    client = HttpAgentServiceClient(
        base_url="http://agent-service",
        service_token="t",
        transport=httpx.ASGITransport(app=agent_app),
    )
    camp_repo = InMemoryCampaignRepository()
    supp_repo = InMemorySuppressionRepository()
    track_repo = InMemoryTrackingRepository()
    campaigns_svc = CampaignService(camp_repo)
    supp_svc = SuppressionService(supp_repo)
    ctrl = CampaignController(
        campaigns=campaigns_svc,
        tracking=CampaignTrackingService(
            campaigns=campaigns_svc,
            tracking_repo=track_repo,
            suppressions=supp_svc,
            mail_sender=DryRunMailSenderAdapter(),
        ),
        suppressions=supp_svc,
        policies=SendingPolicyService(InMemoryPolicyRepository()),
        agent_client=client,
        guards=AgentGuardrailPipeline(),
    )

    # Workflow A: Upload Excel -> AI Agent reads saved Excel rows & personalizes each email
    c1 = await ctrl.create_campaign(
        CreateCampaignRequest(
            name="Excel AI Personalize",
            audience="customers",
            sender_name="Rudresh",
            steps=[StepDTO(position=1, wait_days=0, subject="Default", body="Default body")],
        ),
        actor=HUMAN_FOUNDER,
    )
    xlsx = _make_excel_bytes(
        [
            ["Email", "Full Name", "Company", "Role", "Note"],
            ["vp@steelworks.in", "Kiran Shah", "SteelWorks", "VP Maint", "High-altitude coating challenge"],
        ]
    )
    imp = await ctrl.import_excel(c1.id, filename="sheet.xlsx", content=xlsx, actor=HUMAN_FOUNDER)
    assert imp.imported == 1

    pers = await ctrl.personalize_saved_recipients(
        c1.id, AIPersonalizeCampaignRequest(character="scout"), actor=HUMAN_FOUNDER
    )
    assert pers.personalized == 1
    analytics1 = await ctrl.get_analytics(c1.id, actor=HUMAN_FOUNDER)
    assert "SteelWorks" in analytics1.emails[0].subject
    assert "High-altitude coating challenge" in analytics1.emails[0].body_text

    # Workflow B: Scrape VCs from Internet -> Auto-Fill Sheet -> Auto-Personalize every VC email
    c2 = await ctrl.create_campaign(
        CreateCampaignRequest(
            name="VC Scrape Campaign",
            audience="investors",
            sender_name="Rudresh",
            steps=[StepDTO(position=1, wait_days=0, subject="Seed Round", body="Hi")],
        ),
        actor=HUMAN_FOUNDER,
    )
    scraped = await ctrl.scrape_and_fill(
        c2.id,
        AIScrapeCampaignRequest(
            query="DeepTech robotics VCs",
            geography="India",
            max_results=5,
            character="atlas",
            auto_personalize=True,
            topic="Aerora Seed Round",
            ask="15-min intro call",
        ),
        actor=HUMAN_FOUNDER,
    )
    assert scraped.discovered == 1
    assert scraped.imported == 1
    assert scraped.personalized == 1
    analytics2 = await ctrl.get_analytics(c2.id, actor=HUMAN_FOUNDER)
    assert analytics2.emails[0].email == "deals@orbitalvc.example.org"
    assert "Orbital Ventures" in analytics2.emails[0].subject
    assert "robotics" in (analytics2.emails[0].note or "").lower()
