"""Phase 1 Email Campaign safety, outbox, provider capability & boundary tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.platform.errors import ConflictError
from src.platform.fx.container import build_platform_container
from src.platform.modules.campaigns.domain import (
    CampaignEntity,
    CampaignStepVO,
    content_sha256,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SuppressionService,
)
from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailAmbiguousError,
    MailPreDispatchError,
    MailSendReceipt,
)
from src.platform.providers.mail.smtp_provider import SmtpChannelProvider


class _MemCampaignRepo:
    def __init__(self, campaign: CampaignEntity) -> None:
        self._campaign = campaign

    async def list_campaigns(self, *, audiences, limit=50, offset=0):
        return [self._campaign], 1

    async def get_by_id(self, campaign_id: int):
        return self._campaign if self._campaign.id == campaign_id else None

    async def save(self, entity: CampaignEntity):
        self._campaign = entity
        return entity

    async def save_recipient_drafts(self, campaign_id, drafts_by_recipient, *, written_by):
        return 0


class _MemSuppressionRepo:
    def __init__(self) -> None:
        self.added: list[tuple[str, str, str]] = []

    async def list_active(self, *, limit=500):
        return []

    async def get_active_sets(self):
        return set(), set()

    async def add(self, entity):
        self.added.append((entity.scope, entity.value, entity.reason))
        entity.id = len(self.added)
        return entity

    async def lift(self, suppression_id, *, reason, actor):
        return None


class _ReserveTrackingRepo:
    def __init__(self, pending: list[dict]) -> None:
        self.pending = pending
        self.reserved: list[dict] = []
        self.completed: list[dict] = []
        self.commit_order: list[str] = []

    async def list_pending_dispatches(self, campaign, *, limit):
        return self.pending[:limit]

    async def reserve_dispatch(self, **kwargs):
        self.reserved.append(kwargs)
        self.commit_order.append("reserve")
        return len(self.reserved)

    async def complete_dispatch(self, ledger_id, **kwargs):
        self.completed.append({"ledger_id": ledger_id, **kwargs})
        self.commit_order.append(f"complete:{kwargs['status']}")

    async def is_suppressed(self, email: str) -> bool:
        return False

    async def count_sent_today(self, campaign_id=None) -> int:
        return 0

    async def stage_next_steps(self, campaign, *, now=None) -> int:
        return 0

    async def list_sent_threads(self, campaign_id: int):
        return {}


class _FakeMailProvider:
    identifier = "fake_smtp"
    supports_reply_sync = False

    def __init__(self, *, mode: str = "ok", order_log: list[str] | None = None) -> None:
        self.mode = mode
        self.order_log = order_log if order_log is not None else []
        self.sent: list[dict] = []

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        thread_id: str | None = None,
        reply_to: str | None = None,
        references: str | None = None,
        unsubscribe_url: str | None = None,
    ) -> MailSendReceipt:
        self.order_log.append("provider_send")
        if self.mode == "ambiguous":
            raise MailAmbiguousError("SMTP timed out after DATA")
        if self.mode == "pre_dispatch":
            raise MailPreDispatchError("550 recipient rejected")
        self.sent.append(
            {
                "recipient": recipient,
                "subject": subject,
                "body_text": body_text,
                "unsubscribe_url": unsubscribe_url,
            }
        )
        return MailSendReceipt(
            provider=self.identifier,
            provider_message_id="msg-1",
            thread_id="thr-1",
        )

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        return []


def _make_campaign(state: str = "draft", approved_by: str | None = None) -> CampaignEntity:
    return CampaignEntity(
        id=1,
        name="Seed Outreach",
        audience="investors",
        sender_name="Rudresh",
        created_by="founder@aerora.in",
        state=state,  # type: ignore[arg-type]
        approved_by=approved_by,
        steps=[CampaignStepVO(position=1, wait_days=0, subject="Hello", body="Body text")],
    )


@pytest.mark.parametrize("state", ["draft", "pending_approval", "paused", "cancelled", "finished"])
@pytest.mark.asyncio
async def test_live_dispatch_blocks_non_active_campaigns(state: str):
    campaign = _make_campaign(state=state, approved_by="founder@aerora.in")
    svc = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=_ReserveTrackingRepo([]),  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=_FakeMailProvider(),
    )
    with pytest.raises(ConflictError):
        await svc.dispatch_campaign(1, actor="founder@aerora.in", dry_run=False)


@pytest.mark.asyncio
async def test_live_dispatch_requires_human_approver():
    campaign = _make_campaign(state="active", approved_by=None)
    svc = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=_ReserveTrackingRepo([]),  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=_FakeMailProvider(),
    )
    with pytest.raises(ConflictError):
        await svc.dispatch_campaign(1, actor="founder@aerora.in", dry_run=False)


@pytest.mark.asyncio
async def test_reserve_commits_before_provider_send_and_adds_unsubscribe_footer():
    campaign = _make_campaign(state="active", approved_by="founder@aerora.in")
    repo = _ReserveTrackingRepo(
        [
            {
                "message_id": 10,
                "recipient_id": 20,
                "recipient_address": "partner@vc.example",
                "subject": "Aerora seed",
                "body_text": "Hi there, quick note.",
                "step": 1,
            }
        ]
    )
    provider = _FakeMailProvider(mode="ok", order_log=repo.commit_order)

    async def commit_cb():
        repo.commit_order.append("commit_before_send")

    svc = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=repo,  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=provider,
    )
    result = await svc.dispatch_campaign(
        1, actor="founder@aerora.in", dry_run=False, before_send_commit=commit_cb
    )

    assert result["sent"] == 1
    assert result["provider"] == "fake_smtp"
    assert repo.commit_order == ["reserve", "commit_before_send", "provider_send", "complete:sent"]
    assert "STOP" in provider.sent[0]["body_text"]
    assert repo.reserved[0]["content_sha256"] == content_sha256("Aerora seed", "Hi there, quick note.")


@pytest.mark.asyncio
async def test_ambiguous_and_pre_dispatch_failures_recorded_distinctly():
    campaign = _make_campaign(state="active", approved_by="founder@aerora.in")
    pending = [
        {
            "message_id": 11,
            "recipient_id": 21,
            "recipient_address": "lead@vc.example",
            "subject": "Hello",
            "body_text": "Note",
            "step": 1,
        }
    ]

    repo_amb = _ReserveTrackingRepo(pending)
    svc_amb = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=repo_amb,  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=_FakeMailProvider(mode="ambiguous"),
    )
    res_amb = await svc_amb.dispatch_campaign(1, actor="founder@aerora.in", dry_run=False)
    assert res_amb["ambiguous"] == 1
    assert res_amb["failed"] == 0
    assert repo_amb.completed[0]["status"] == "ambiguous"

    repo_fail = _ReserveTrackingRepo(pending)
    svc_fail = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=repo_fail,  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=_FakeMailProvider(mode="pre_dispatch"),
    )
    res_fail = await svc_fail.dispatch_campaign(1, actor="founder@aerora.in", dry_run=False)
    assert res_fail["failed"] == 1
    assert res_fail["ambiguous"] == 0
    assert repo_fail.completed[0]["status"] == "failed_safe"


@pytest.mark.asyncio
async def test_smtp_reply_sync_reports_unsupported_honestly():
    campaign = _make_campaign(state="active", approved_by="founder@aerora.in")
    svc = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=_ReserveTrackingRepo([]),  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=SmtpChannelProvider(),
    )
    res = await svc.sync_replies(1)
    assert res["supported"] is False
    assert res["provider"] == "smtp"
    assert "does not support" in res["reason"]


def test_platform_container_resolves_mail_channel_dynamically(monkeypatch):
    for k in (
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_REFRESH_TOKEN",
        "GMAIL_SENDER_ADDRESS",
        "SMTP_HOST",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_FROM",
        "DEFAULT_MAIL_CHANNEL",
    ):
        monkeypatch.delenv(k, raising=False)

    container = build_platform_container()
    assert container.resolve_mail_sender().identifier == "gmail"

    # Now configure SMTP after startup without rebuilding the container.
    monkeypatch.setenv("SMTP_HOST", "smtpout.secureserver.net")
    monkeypatch.setenv("SMTP_USER", "narendra@aeroradynamics.in")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_FROM", "narendra@aeroradynamics.in")
    assert container.resolve_mail_sender().identifier == "smtp"


def test_campaign_module_layering_and_zero_router_commits():
    base = Path("src/platform/modules/campaigns")
    for name in ("domain.py", "ports.py", "schemas.py", "service.py", "controller.py", "router.py"):
        tree = ast.parse((base / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("sqlalchemy"), f"{name} imports sqlalchemy"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("sqlalchemy"), f"{name} imports sqlalchemy"

    router_src = (base / "router.py").read_text()
    assert "session.commit(" not in router_src


@pytest.mark.asyncio
async def test_cooldown_blocks_resending_same_email_within_7_days():
    from datetime import datetime

    campaign = _make_campaign(state="active", approved_by="founder@aerora.in")
    repo = _ReserveTrackingRepo(
        [
            {
                "message_id": 99,
                "recipient_id": 100,
                "recipient_address": "already@vc.example",
                "subject": "Second outreach",
                "body_text": "Checking in again.",
                "step": 1,
            }
        ]
    )

    async def _recent(email: str, *, days: int):
        assert days == 7
        return datetime(2026, 12, 28, 10, 0, 0)

    repo.last_sent_within_days = _recent  # type: ignore[attr-defined]
    provider = _FakeMailProvider(mode="ok")

    svc = CampaignTrackingService(
        campaigns=CampaignService(_MemCampaignRepo(campaign)),
        tracking_repo=repo,  # type: ignore[arg-type]
        suppressions=SuppressionService(_MemSuppressionRepo()),
        mail_sender=provider,
    )
    result = await svc.dispatch_campaign(1, actor="founder@aerora.in", dry_run=False)
    assert result["sent"] == 0
    assert result["skipped_suppressed"] == 1
    assert result["results"][0]["status"] == "cooldown_blocked"
    assert len(provider.sent) == 0

