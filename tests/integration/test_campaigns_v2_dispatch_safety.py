"""Postgres integration tests for Phase 1 v2 campaign dispatch safety.

Verifies against real PostgreSQL constraints and transactions:
1. Atomic job claiming + reserve-before-send prevents duplicate sends under concurrency.
2. MailAmbiguousError records AMBIGUOUS in SendLedger and is never auto-retried.
3. Editing a recipient email after approval revokes OutreachApproval and blocks dispatch.
4. Cross-campaign 7-day cooldown blocks emailing the same address again.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from src.config.constants import DispatchStatus
from src.database.models import SendLedger
from src.platform.modules.campaigns.domain import CampaignStepVO
from src.platform.modules.campaigns.jobs import run_dispatch_job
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
from src.platform.providers.mail.base import (
    InboundReplyRecord,
    MailAmbiguousError,
    MailSendReceipt,
)
from src.platform.utils.excel_parser import ParsedRecipientRow
from tests.integration.conftest import requires_db

pytestmark = [requires_db, pytest.mark.asyncio]


class _CountingFakeProvider:
    identifier = "fake_mail"
    supports_reply_sync = False

    def __init__(self, *, ambiguous: bool = False) -> None:
        self.ambiguous = ambiguous
        self.sent_calls: list[dict] = []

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
        self.sent_calls.append({"recipient": recipient, "subject": subject})
        if self.ambiguous:
            raise MailAmbiguousError("Simulated provider timeout after DATA")
        return MailSendReceipt(
            provider=self.identifier,
            provider_message_id=f"msg-{len(self.sent_calls)}",
            thread_id=f"thr-{len(self.sent_calls)}",
        )

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        return []


async def _seed_approved_campaign(maker, *, email: str, name: str = "Phase 1 PG Test") -> tuple[int, int]:
    async with maker() as session:
        campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
        tracking_repo = SqlAlchemyCampaignTrackingRepository(session)
        created = await campaigns.create_campaign(
            name=name,
            audience="investors",
            sender_name="Rudresh",
            created_by="founder@aerora.example",
            steps=[CampaignStepVO(position=1, wait_days=0, subject="Hi {{name}}", body="Note for {{company}}")],
        )
        assert created.id is not None
        await tracking_repo.import_recipients(
            created,
            [
                ParsedRecipientRow(
                    row_number=2,
                    email=email,
                    full_name="Asha Partner",
                    organization="DeepTech VC",
                    role="Partner",
                )
            ],
            suppressed_emails=set(),
            suppressed_domains=set(),
        )
        await campaigns.submit_for_approval(created.id)
        await campaigns.approve_and_start(created.id, approver="founder@aerora.example")
        await tracking_repo.approve_campaign_messages(created.id, approver="founder@aerora.example")
        records = await tracking_repo.list_tracking_records(created.id)
        await session.commit()
        return created.id, records[0].recipient_id


async def test_concurrent_dispatch_job_claims_send_at_most_once(maker, monkeypatch):
    campaign_id, _ = await _seed_approved_campaign(maker, email="concurrent@vc.example")
    provider = _CountingFakeProvider()
    monkeypatch.setattr(
        "src.platform.modules.campaigns.jobs.MailChannelManager.resolve_default",
        lambda self, prefer_live=True: provider,
    )

    async with maker() as session:
        job_repo = SqlAlchemyDispatchJobRepository(session)
        job, _ = await job_repo.enqueue_dispatch_job(
            campaign_id=campaign_id,
            requested_by="founder@aerora.example",
            limit=10,
            dry_run=False,
            idempotency_key="idem-concurrent-1",
        )
        # Re-enqueuing with the same idempotency key returns the exact same job.
        same_job, _ = await job_repo.enqueue_dispatch_job(
            campaign_id=campaign_id,
            requested_by="founder@aerora.example",
            limit=10,
            dry_run=False,
            idempotency_key="idem-concurrent-1",
        )
        assert same_job.id == job.id
        await session.commit()

    assert job.id is not None
    r1, r2 = await asyncio.gather(
        run_dispatch_job(maker, job.id),
        run_dispatch_job(maker, job.id),
    )
    assert len(provider.sent_calls) == 1
    assert {r1["status"], r2["status"]} <= {"completed", "running"}


async def test_ambiguous_send_is_recorded_and_never_retried(maker):
    campaign_id, _ = await _seed_approved_campaign(maker, email="ambiguous@vc.example")
    provider = _CountingFakeProvider(ambiguous=True)

    async with maker() as session:
        tracking = CampaignTrackingService(
            campaigns=CampaignService(SqlAlchemyCampaignRepository(session)),
            tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
            suppressions=SuppressionService(SqlAlchemySuppressionRepository(session)),
            mail_sender=provider,
            policies=SendingPolicyService(SqlAlchemySendingPolicyRepository(session)),
        )
        first = await tracking.dispatch_campaign(
            campaign_id, actor="founder@aerora.example", before_send_commit=session.commit
        )
        await session.commit()
        assert first["ambiguous"] == 1
        assert len(provider.sent_calls) == 1

        # Second dispatch MUST NOT retry the AMBIGUOUS ledger entry.
        second = await tracking.dispatch_campaign(
            campaign_id, actor="founder@aerora.example", before_send_commit=session.commit
        )
        await session.commit()
        assert second["attempted"] == 0
        assert len(provider.sent_calls) == 1

        row = await session.scalar(
            select(SendLedger).where(SendLedger.recipient_normalized == "ambiguous@vc.example")
        )
        assert row is not None
        assert row.dispatch_status == DispatchStatus.AMBIGUOUS


async def test_edit_after_approval_blocks_send_until_reapproved_and_cooldown_blocks_second_campaign(maker):
    campaign_id, recipient_id = await _seed_approved_campaign(maker, email="edited@vc.example")
    provider = _CountingFakeProvider()

    async with maker() as session:
        tracking_repo = SqlAlchemyCampaignTrackingRepository(session)
        tracking = CampaignTrackingService(
            campaigns=CampaignService(SqlAlchemyCampaignRepository(session)),
            tracking_repo=tracking_repo,
            suppressions=SuppressionService(SqlAlchemySuppressionRepository(session)),
            mail_sender=provider,
            policies=SendingPolicyService(SqlAlchemySendingPolicyRepository(session)),
        )
        # Edit revokes approval -> send must skip!
        await tracking_repo.update_recipient_email(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            subject="Changed subject",
            body_text="Unreviewed body",
            written_by="founder@aerora.example",
        )
        await session.commit()

        blocked = await tracking.dispatch_campaign(
            campaign_id, actor="founder@aerora.example", before_send_commit=session.commit
        )
        await session.commit()
        assert blocked["sent"] == 0
        assert len(provider.sent_calls) == 0

        # Human re-approves -> send succeeds!
        await tracking_repo.approve_campaign_messages(campaign_id, approver="founder@aerora.example")
        await session.commit()
        sent = await tracking.dispatch_campaign(
            campaign_id, actor="founder@aerora.example", before_send_commit=session.commit
        )
        await session.commit()
        assert sent["sent"] == 1
        assert len(provider.sent_calls) == 1

    # Second campaign targeting the SAME address within 7 days is blocked by cooldown!
    second_id, _ = await _seed_approved_campaign(
        maker, email="edited@vc.example", name="Second Campaign Cooldown Check"
    )
    async with maker() as session:
        tracking = CampaignTrackingService(
            campaigns=CampaignService(SqlAlchemyCampaignRepository(session)),
            tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
            suppressions=SuppressionService(SqlAlchemySuppressionRepository(session)),
            mail_sender=provider,
            policies=SendingPolicyService(SqlAlchemySendingPolicyRepository(session)),
        )
        res = await tracking.dispatch_campaign(
            second_id, actor="founder@aerora.example", before_send_commit=session.commit
        )
        await session.commit()
        assert res["sent"] == 0
        assert res["results"][0]["status"] == "cooldown_blocked"
        assert len(provider.sent_calls) == 1
