"""TDD tests for per-email approval visibility, single-recipient approval,
enriched sent history (recipient details + body + approver), and live IMAP/Gmail
mailbox history endpoint.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from types import SimpleNamespace

import openpyxl
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.integrations.smtp.client import _discover_imap_folder
from src.investors.models import InvestorActivity
from src.outreach.models import (
    Campaign,
    CampaignRecipient,
    CampaignStep,
    SendingPolicy,
)
from src.platform.errors import ForbiddenError
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.repository import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemyDispatchJobRepository,
    SqlAlchemySendingPolicyRepository,
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.schemas import (
    CreateCampaignRequest,
    DispatchCampaignRequest,
    StepDTO,
    UpdateRecipientEmailRequest,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)
from src.platform.outbox.models import CampaignDispatchJob, OutboxEvent
from src.platform.providers.mail.base import MailboxMessageRecord
from src.platform.providers.mail.dryrun_provider import DryRunChannelProvider
from src.platform.providers.mail.smtp_provider import SmtpChannelProvider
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


async def _make_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        included = {t.name for t in _TEST_TABLES}
        for tbl in _TEST_TABLES:
            for fk in tbl.foreign_keys:
                parent_name = fk.column.table.name
                if parent_name not in included:
                    await conn.execute(
                        text(
                            f'CREATE TABLE IF NOT EXISTS "{parent_name}" (id INTEGER PRIMARY KEY)'
                        )
                    )
                    included.add(parent_name)
        for tbl in _TEST_TABLES:
            await conn.run_sync(tbl.create, checkfirst=True)

    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _human_actor(actor_id: str = "founder@aeroradynamics.in") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        kind="human",
        permissions={
            "sales.read",
            "sales.write",
            "sales.approve",
            "fundraising.read",
            "fundraising.write",
            "fundraising.approve",
        },
    )


def _agent_actor() -> ActorContext:
    return ActorContext(
        actor_id="agent:atlas",
        kind="agent",
        agent_id="atlas",
        permissions={
            "sales.read",
            "sales.write",
            "sales.approve",
            "fundraising.read",
            "fundraising.write",
            "fundraising.approve",
        },
    )


def _build_ctrl(session, mail_sender=None) -> CampaignController:
    camp_repo = SqlAlchemyCampaignRepository(session)
    track_repo = SqlAlchemyCampaignTrackingRepository(session)
    supp_repo = SqlAlchemySuppressionRepository(session)
    pol_repo = SqlAlchemySendingPolicyRepository(session)
    job_repo = SqlAlchemyDispatchJobRepository(session)

    campaigns = CampaignService(camp_repo)
    suppressions = SuppressionService(supp_repo)
    policies = SendingPolicyService(pol_repo)
    tracking = CampaignTrackingService(
        campaigns=campaigns,
        tracking_repo=track_repo,
        suppressions=suppressions,
        mail_sender=mail_sender or DryRunChannelProvider(),
        dispatch_jobs=job_repo,
        policies=policies,
    )
    return CampaignController(
        campaigns=campaigns,
        tracking=tracking,
        suppressions=suppressions,
        policies=policies,
        agent_client=SimpleNamespace(),
        guards=AgentGuardrailPipeline(),
    )


def _excel_bytes(rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_per_email_approval_lifecycle_and_single_recipient_approve():
    engine, factory = await _make_session_factory()
    try:
        async with factory() as session:
            ctrl = _build_ctrl(session)
            actor = _human_actor()

            camp = await ctrl.create_campaign(
                CreateCampaignRequest(
                    name="Seed VC Batch",
                    audience="investors",
                    sender_name="Narendra",
                    steps=[
                        StepDTO(
                            position=1,
                            wait_days=0,
                            subject="Aerora x {{company}}",
                            body="Hi {{name}}, excited about {{company}}.",
                        )
                    ],
                ),
                actor=actor,
            )

            xlsx = _excel_bytes(
                [
                    ["Email", "Full Name", "Company", "Role"],
                    ["asha@speciale.vc", "Asha Rao", "Speciale Invest", "Partner"],
                    ["vikram@pi.vc", "Vikram Singh", "pi Ventures", "Principal"],
                ]
            )
            await ctrl.import_excel(camp.id, filename="vcs.xlsx", content=xlsx, actor=actor)

            # Initially both drafts are unapproved
            analytics = await ctrl.get_analytics(camp.id, actor=actor)
            assert analytics.summary.total_recipients == 2
            assert analytics.summary.pending_approval == 2
            assert analytics.summary.approved_ready == 0
            assert all(e.is_approved is False for e in analytics.emails)

            first = analytics.emails[0]
            second = analytics.emails[1]

            # Agent cannot approve a single recipient email (HITL guardrail)
            with pytest.raises(ForbiddenError):
                await ctrl.approve_recipient_email(
                    camp.id, first.recipient_id, actor=_agent_actor()
                )

            # Human approves only the first recipient email
            res = await ctrl.approve_recipient_email(camp.id, first.recipient_id, actor=actor)
            assert res.approved is True
            assert res.approved_by == actor.actor_id
            assert res.recipient_id == first.recipient_id

            analytics_after = await ctrl.get_analytics(camp.id, actor=actor)
            assert analytics_after.summary.approved_ready == 1
            assert analytics_after.summary.pending_approval == 1
            by_id = {e.recipient_id: e for e in analytics_after.emails}
            assert by_id[first.recipient_id].is_approved is True
            assert by_id[first.recipient_id].approved_by == actor.actor_id
            assert by_id[second.recipient_id].is_approved is False

            # Editing the approved email immediately revokes its approval
            await ctrl.update_recipient_email(
                camp.id,
                first.recipient_id,
                UpdateRecipientEmailRequest(
                    subject="Updated subject",
                    body_text="Updated personalized body for Asha.",
                ),
                actor=actor,
            )
            analytics_edited = await ctrl.get_analytics(camp.id, actor=actor)
            assert analytics_edited.summary.approved_ready == 0
            assert analytics_edited.summary.pending_approval == 2
            assert analytics_edited.emails[0].is_approved is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sent_history_includes_recipient_context_body_and_approver():
    engine, factory = await _make_session_factory()
    try:
        async with factory() as session:
            mail = DryRunChannelProvider()
            ctrl = _build_ctrl(session, mail_sender=mail)
            actor = _human_actor("narendra@aeroradynamics.in")

            camp = await ctrl.create_campaign(
                CreateCampaignRequest(
                    name="Q1 DeepTech VCs",
                    audience="investors",
                    sender_name="Narendra",
                    steps=[
                        StepDTO(
                            position=1,
                            wait_days=0,
                            subject="Aerora Drones x {{company}}",
                            body="Hi {{name}}, sharing our autonomous industrial drone overview.",
                        )
                    ],
                ),
                actor=actor,
            )
            xlsx = _excel_bytes(
                [
                    ["Email", "Full Name", "Company", "Role"],
                    ["partner@fund.vc", "Meera Nair", "Frontier Fund", "Managing Partner"],
                ]
            )
            await ctrl.import_excel(camp.id, filename="fund.xlsx", content=xlsx, actor=actor)
            await ctrl.approve_and_start(camp.id, actor=actor)
            await ctrl.dispatch_campaign(
                camp.id,
                DispatchCampaignRequest(limit=10, dry_run=False),
                actor=actor,
            )

            history = await ctrl.list_sent_history(actor=actor, days=30, limit=50)
            assert history["total"] == 1
            item = history["items"][0]
            assert item["recipient_email"] == "partner@fund.vc"
            assert item["recipient_name"] == "Meera Nair"
            assert item["organization"] == "Frontier Fund"
            assert "autonomous industrial drone overview" in (item["body_text"] or "")
            assert item["approved_by"] == "narendra@aeroradynamics.in"
            assert item["approved_at"] is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_smtp_provider_mailbox_history_graceful_without_imap(monkeypatch):
    monkeypatch.delenv("IMAP_HOST", raising=False)
    provider = SmtpChannelProvider()
    messages, supported, reason = await provider.fetch_mailbox_messages(folder="sent", limit=10)
    assert supported is False
    assert messages == []
    assert reason and "IMAP_HOST" in reason
    assert "imap.secureserver.net" in reason


@pytest.mark.asyncio
async def test_smtp_provider_mailbox_history_with_imap_configured(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtpout.secureserver.net")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "narendra@aeroradynamics.in")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_FROM", "narendra@aeroradynamics.in")
    monkeypatch.setenv("IMAP_HOST", "imap.secureserver.net")
    monkeypatch.setenv("IMAP_PORT", "993")

    from src.config.settings import get_settings

    get_settings.cache_clear()
    try:
        from src.integrations.smtp.client import SmtpClient

        async def _fake_list_mailbox(self, *, folder="sent", limit=25):
            return [
                {
                    "provider_message_id": "imap-42",
                    "folder": folder,
                    "sender": "narendra@aeroradynamics.in",
                    "recipient": "partner@fund.vc",
                    "subject": "Aerora Seed Overview",
                    "body_text": "Hi Meera, following up on our call.",
                    "snippet": "Hi Meera, following up on our call.",
                    "sent_at": datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc).replace(
                        tzinfo=None
                    ),
                    "thread_id": "<msg-42@aeroradynamics.in>",
                    "rfc_message_id": "<msg-42@aeroradynamics.in>",
                }
            ]

        monkeypatch.setattr(SmtpClient, "list_mailbox_messages", _fake_list_mailbox)
        provider = SmtpChannelProvider()
        messages, supported, reason = await provider.fetch_mailbox_messages(
            folder="sent", limit=10
        )
        assert supported is True
        assert reason is None
        assert len(messages) == 1
        assert isinstance(messages[0], MailboxMessageRecord)
        assert messages[0].recipient == "partner@fund.vc"
        assert messages[0].subject == "Aerora Seed Overview"
    finally:
        get_settings.cache_clear()


def test_discover_imap_folder_detects_sent_special_use_and_common_names():
    class _FakeConn:
        def __init__(self, lines):
            self._lines = lines

        def list(self):
            return "OK", self._lines

    conn_special = _FakeConn(
        [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "Sent Items"',
        ]
    )
    assert _discover_imap_folder(conn_special, "sent") == '"Sent Items"'
    assert _discover_imap_folder(conn_special, "inbox") == "INBOX"

    conn_named = _FakeConn(
        [
            b'(\\HasNoChildren) "." "INBOX"',
            b'(\\HasNoChildren) "." "INBOX.Sent"',
        ]
    )
    assert _discover_imap_folder(conn_named, "sent") == '"INBOX.Sent"'


@pytest.mark.asyncio
async def test_mailbox_history_http_endpoint_returns_strict_dto(monkeypatch):
    from fastapi import FastAPI
    from src.platform.fx.container import build_platform_container
    from src.platform.modules.campaigns.router import router as campaigns_router
    from src.platform.security.policies import get_actor_context

    dry = DryRunChannelProvider()
    await dry.send(
        recipient="vc@example.com",
        subject="Hello VC",
        body_text="Brief intro about Aerora Dynamics.",
    )

    app = FastAPI()
    app.state.platform_container = build_platform_container(mail_sender=dry)
    app.include_router(campaigns_router)
    app.dependency_overrides[get_actor_context] = lambda: _human_actor()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/api/v2/campaigns/mailbox-history?folder=sent&limit=10")
        assert resp.status_code == 200
        body = resp.json()
        assert body["supported"] is True
        assert body["provider"] == "gmail_dry_run"
        assert body["folder"] == "sent"
        assert body["total"] == 1
        assert body["items"][0]["recipient"] == "vc@example.com"
        assert body["items"][0]["subject"] == "Hello VC"
