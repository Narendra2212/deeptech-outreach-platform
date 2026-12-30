"""Phase 0 TDD suite: P0 reliability, safety, SSRF, auth, outbox, Celery & pooling.

Written test-first (RED -> GREEN) per obra/superpowers TDD discipline.
"""

from __future__ import annotations

import inspect
import pathlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import yaml
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import DispatchStatus
from src.database.models import (
    Base,
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.database.types import utcnow
from src.investors.models import InvestorActivity
from src.outreach.models import (
    Campaign,
    CampaignRecipient,
    CampaignStep,
    SendingPolicy,
)
from src.platform.errors import ConflictError, ForbiddenError, ValidationError
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.middleware.error_handler import install_platform_middleware
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.domain import CampaignStepVO
from src.platform.modules.campaigns.repository import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemyDispatchJobRepository,
    SqlAlchemySendingPolicyRepository,
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)
from src.platform.outbox.models import CampaignDispatchJob, OutboxEvent
from src.platform.outbox.relay import OutboxRelay, OutboxWriter
from src.platform.providers.mail.base import InboundReplyRecord, MailSendReceipt
from src.platform.security.policies import (
    POLICY_PERMISSION_MAP,
    Action,
    Section,
    get_actor_context,
)
from src.sales.models import SalesAccount, SalesActivity, SalesContact

_TEST_TABLES = [
    SalesAccount.__table__,
    SalesContact.__table__,
    SalesActivity.__table__,
    InvestorFirm.__table__,
    InvestorPerson.__table__,
    FundraisingRound.__table__,
    InvestorActivity.__table__,
    Campaign.__table__,
    CampaignStep.__table__,
    CampaignRecipient.__table__,
    SendingPolicy.__table__,
    OutreachMessage.__table__,
    OutreachApproval.__table__,
    SendLedger.__table__,
    Suppression.__table__,
    OutboxEvent.__table__,
    CampaignDispatchJob.__table__,
]


async def _make_sqlite_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        included = {t.name for t in _TEST_TABLES}
        for tbl in _TEST_TABLES:
            for fk in tbl.foreign_keys:
                parent = fk.column.table.name
                if parent not in included:
                    await conn.execute(text(f'CREATE TABLE IF NOT EXISTS "{parent}" (id INTEGER PRIMARY KEY)'))
                    included.add(parent)
        await conn.run_sync(Base.metadata.create_all, tables=_TEST_TABLES)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Task 1: Redis noeviction, healthchecks & Celery delivery guarantees
# ---------------------------------------------------------------------------


def test_prod_compose_redis_noeviction_and_healthchecks() -> None:
    compose = yaml.safe_load(pathlib.Path("docker/docker-compose.prod.yml").read_text())
    services = compose["services"]

    redis_cmd = str(services["redis"].get("command", ""))
    assert "noeviction" in redis_cmd
    assert "allkeys-lru" not in redis_cmd
    assert "healthcheck" in services["redis"]
    assert "healthcheck" in services["db"]


def test_celery_reliability_and_queue_isolation_config() -> None:
    from src.scheduler.celery_app import celery_app
    import src.scheduler.tasks  # noqa: F401 - ensure task routes/limits loaded

    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    vis = (celery_app.conf.broker_transport_options or {}).get("visibility_timeout", 0)
    assert vis >= 7200
    assert celery_app.conf.task_time_limit < vis
    assert celery_app.conf.task_soft_time_limit is not None
    assert celery_app.conf.task_soft_time_limit < celery_app.conf.task_time_limit
    routes = celery_app.conf.task_routes or {}
    assert routes.get("src.scheduler.tasks.dispatch_campaign_job", {}).get("queue") == "mail"
    assert routes.get("src.scheduler.tasks.studio_media", {}).get("queue") == "media"


# ---------------------------------------------------------------------------
# Task 2: Outbox atomicity, stuck-job sweeper & AMBIGUOUS post-reserve safety
# ---------------------------------------------------------------------------


class _ExplodingUnexpectedMail:
    identifier = "exploding_mail"
    supports_reply_sync = False

    async def send(self, **kwargs) -> MailSendReceipt:
        raise RuntimeError("Socket reset after SMTP DATA")

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        return []


@pytest.mark.asyncio
async def test_unknown_exception_after_reserve_marks_ambiguous_not_failed_safe() -> None:
    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
            tracking_repo = SqlAlchemyCampaignTrackingRepository(session)
            tracking = CampaignTrackingService(
                campaigns=campaigns,
                tracking_repo=tracking_repo,
                suppressions=suppressions,
                mail_sender=_ExplodingUnexpectedMail(),
            )
            camp = await campaigns.create_campaign(
                name="Ambiguous Test",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Hi {{company}}", "Hello {{name}}")],
            )
            from src.platform.utils.excel_parser import ParsedRecipientRow

            await tracking.import_parsed_rows(
                camp.id or 0,
                [ParsedRecipientRow(2, "vc@fund.vc", "Jane Doe", "DeepTech Fund")],
            )
            await campaigns.submit_for_approval(camp.id or 0)
            await campaigns.approve_and_start(camp.id or 0, approver="founder")
            await tracking.approve_campaign_messages(camp.id or 0, approver="founder")
            await session.commit()

            outcome = await tracking.dispatch_campaign(
                camp.id or 0,
                actor="founder",
                limit=5,
                dry_run=False,
                before_send_commit=session.commit,
            )
            await session.commit()

            assert outcome["ambiguous"] == 1
            assert outcome["failed"] == 0
            ledger = await session.scalar(select(SendLedger).limit(1))
            assert ledger is not None
            assert ledger.dispatch_status == DispatchStatus.AMBIGUOUS
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_outbox_writer_publish_is_idempotent_under_duplicate_dedupe_key() -> None:
    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            writer = OutboxWriter(session)
            e1 = await writer.publish(
                event_type="campaign.dispatch_requested",
                aggregate_type="campaign",
                aggregate_id=1,
                payload={"job_id": 1},
                dedupe_key="dup-key-1",
            )
            e2 = await writer.publish(
                event_type="campaign.dispatch_requested",
                aggregate_type="campaign",
                aggregate_id=1,
                payload={"job_id": 1},
                dedupe_key="dup-key-1",
            )
            assert e1.id == e2.id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sweep_stuck_dispatch_jobs_flags_stale_running_as_ambiguous() -> None:
    from src.platform.modules.campaigns.jobs import sweep_stuck_dispatch_jobs

    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            camp = await campaigns.create_campaign(
                name="Stuck Job Test",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Subj", "Body")],
            )
            stale_time = utcnow() - timedelta(minutes=30)
            running_job = CampaignDispatchJob(
                campaign_id=camp.id or 0,
                requested_by="founder",
                dry_run=False,
                limit=10,
                status="running",
                created_at=stale_time,
                started_at=stale_time,
            )
            session.add(running_job)
            await session.commit()
            job_id = running_job.id

        summary = await sweep_stuck_dispatch_jobs(maker, stale_running_minutes=15)
        assert summary["flagged_ambiguous"] == 1

        async with maker() as session:
            refreshed = await session.get(CampaignDispatchJob, job_id)
            assert refreshed is not None
            assert refreshed.status == "ambiguous"
            assert refreshed.finished_at is not None
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Task 3: Auth fail-closed, permission alignment & canonical error envelope
# ---------------------------------------------------------------------------


def test_agent_id_header_fails_closed_when_service_token_unset(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_SERVICE_TOKEN", raising=False)
    caller = SimpleNamespace(name="alice", permissions={"sales.read", "sales.write"})
    req = SimpleNamespace(headers={"X-Agent-Id": "agent:atlas"})
    with pytest.raises(ForbiddenError):
        get_actor_context(caller, req)  # type: ignore[arg-type]


def test_campaign_approve_and_dispatch_policies_require_approve_permission() -> None:
    assert "sales.approve" in POLICY_PERMISSION_MAP[(Section.CAMPAIGNS, Action.APPROVE)]
    assert "sales.write" not in POLICY_PERMISSION_MAP[(Section.CAMPAIGNS, Action.APPROVE)]
    assert "sales.approve" in POLICY_PERMISSION_MAP[(Section.CAMPAIGNS, Action.DISPATCH)]
    assert "sales.write" not in POLICY_PERMISSION_MAP[(Section.CAMPAIGNS, Action.DISPATCH)]


@pytest.mark.asyncio
async def test_sync_replies_controller_requires_write_permission() -> None:
    campaigns = MagicMock()
    campaigns.get_campaign = AsyncMock(return_value=SimpleNamespace(id=1, area="fundraising"))
    tracking = MagicMock()
    tracking.sync_replies = AsyncMock(return_value={"campaign_id": 1})
    controller = CampaignController(
        campaigns=campaigns,
        tracking=tracking,
        suppressions=MagicMock(),
        policies=MagicMock(),
        agent_client=MagicMock(),
        guards=AgentGuardrailPipeline(),
    )
    read_only_actor = ActorContext(
        actor_id="viewer",
        kind="human",
        permissions=frozenset({"fundraising.read"}),
    )
    with pytest.raises(ForbiddenError):
        await controller.sync_replies(1, days=30, actor=read_only_actor)


def test_error_envelope_includes_request_id_and_retryable() -> None:
    app = FastAPI()
    install_platform_middleware(app)

    @app.get("/boom")
    async def boom():
        raise ConflictError("Already exists")

    client = TestClient(app)
    resp = client.get("/boom", headers={"X-Request-Id": "req-phase0-123"})
    assert resp.status_code == 409
    body = resp.json()
    assert body["request_id"] == "req-phase0-123"
    assert body["retryable"] is False
    assert body["error"] == "conflict"


# ---------------------------------------------------------------------------
# Task 4: SSRF hardening (fail-closed DNS, redirect bypass block, MX check)
# ---------------------------------------------------------------------------


def test_ssrf_blocks_dns_failure_and_private_ips(monkeypatch) -> None:
    from packages.net.ssrf import is_safe_public_url

    assert is_safe_public_url("http://169.254.169.254/latest/meta-data/") is False
    assert is_safe_public_url("http://127.0.0.1:8000/health") is False

    def _fail_dns(*_args, **_kwargs):
        raise OSError("DNS lookup failed")

    monkeypatch.setattr("socket.getaddrinfo", _fail_dns)
    assert is_safe_public_url("https://nonexistent.invalid/page") is False


@pytest.mark.asyncio
async def test_httpx_fetcher_blocks_302_redirect_to_imds(monkeypatch) -> None:
    from apps.agent_service.workflows.discovery_service import HttpxWebFetcher

    def _public_dns(host, *_args, **_kwargs):
        if host == "public.example.com":
            return [(2, 1, 6, "", ("93.184.216.34", 0))]
        raise OSError("unexpected host")

    monkeypatch.setattr("socket.getaddrinfo", _public_dns)

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        )

    transport = httpx.MockTransport(_handler)
    fetcher = HttpxWebFetcher(transport=transport)
    with pytest.raises(ValueError, match="Blocked unsafe/private URL"):
        await fetcher.fetch_html("https://public.example.com/start")


@pytest.mark.asyncio
async def test_smtp_validator_blocks_private_mx_host() -> None:
    from src.email_verification.validator import EmailValidator

    validator = EmailValidator()
    status, msg = await validator._verify_smtp("user@example.com", "127.0.0.1")
    assert status.value == "unknown"
    assert msg is not None and "unsafe" in msg.lower()


# ---------------------------------------------------------------------------
# Task 5: Content Studio bounded pool & async auth offload
# ---------------------------------------------------------------------------


def test_content_studio_db_exposes_bounded_pool_lifecycle() -> None:
    from src.content_studio import db as studio_db

    assert hasattr(studio_db, "get_pool")
    assert hasattr(studio_db, "close_pool")


def test_content_studio_require_role_uses_run_in_threadpool() -> None:
    from src.content_studio import auth as studio_auth

    src = inspect.getsource(studio_auth.require_role)
    assert "run_in_threadpool" in src


# ---------------------------------------------------------------------------
# Task 6: Tx-free external calls & Idempotency-Key payload conflict
# ---------------------------------------------------------------------------


def test_no_db_external_routes_do_not_inject_db_session() -> None:
    from src.platform.modules.campaigns.router import list_agent_characters, scrape_direct_urls
    from src.platform.modules.agents.router import run_agent

    assert "session" not in inspect.signature(list_agent_characters).parameters
    assert "session" not in inspect.signature(scrape_direct_urls).parameters
    assert "session" not in inspect.signature(run_agent).parameters


@pytest.mark.asyncio
async def test_idempotency_key_payload_mismatch_raises_422_validation_error() -> None:
    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            camp = await campaigns.create_campaign(
                name="Idempotency Test",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Subj", "Body")],
            )
            repo = SqlAlchemyDispatchJobRepository(session)
            job1, _ = await repo.enqueue_dispatch_job(
                campaign_id=camp.id or 0,
                requested_by="founder",
                limit=10,
                dry_run=True,
                idempotency_key="idem-key-xyz",
            )
            # Exact replay returns same job
            job2, _ = await repo.enqueue_dispatch_job(
                campaign_id=camp.id or 0,
                requested_by="founder",
                limit=10,
                dry_run=True,
                idempotency_key="idem-key-xyz",
            )
            assert job1.id == job2.id

            # Same key with different payload must raise 422 ValidationError
            with pytest.raises(ValidationError, match="Idempotency-Key"):
                await repo.enqueue_dispatch_job(
                    campaign_id=camp.id or 0,
                    requested_by="founder",
                    limit=25,
                    dry_run=False,
                    idempotency_key="idem-key-xyz",
                )
    finally:
        await engine.dispose()
