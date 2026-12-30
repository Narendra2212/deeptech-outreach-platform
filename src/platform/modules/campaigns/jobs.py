"""Worker job handlers for v2 email campaigns (outbox + async dispatch)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.config.settings import get_settings
from src.database.types import utcnow
from src.outreach.models import Campaign, CampaignState
from src.platform.modules.campaigns.domain import DispatchJobEntity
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
from src.platform.providers.mail.manager import MailChannelManager
from src.utils.logging import get_logger

logger = get_logger(__name__)


async def run_dispatch_job(
    session_maker: async_sessionmaker,
    job_id: int,
    *,
    respect_working_hours: bool = False,
) -> dict:
    """Execute one queued CampaignDispatchJob with reserve-before-send safety."""
    async with session_maker() as session:
        now = utcnow()
        # Atomic conditional claim: only one worker may transition queued -> running.
        claim = await session.execute(
            update(CampaignDispatchJob)
            .where(
                CampaignDispatchJob.id == job_id,
                CampaignDispatchJob.status == "queued",
            )
            .values(status="running", started_at=now)
        )
        await session.commit()
        if claim.rowcount != 1:
            existing = await session.get(CampaignDispatchJob, job_id)
            if existing is None:
                return {"job_id": job_id, "status": "not_found"}
            return {"job_id": job_id, "status": existing.status, "already_claimed": True}

        job_row = await session.get(CampaignDispatchJob, job_id)
        if job_row is None:
            return {"job_id": job_id, "status": "not_found"}

        campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
        suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
        policies = SendingPolicyService(SqlAlchemySendingPolicyRepository(session))
        tracking_repo = SqlAlchemyCampaignTrackingRepository(session)
        job_repo = SqlAlchemyDispatchJobRepository(session)
        mail_sender = MailChannelManager().resolve_default(prefer_live=True)

        tracking = CampaignTrackingService(
            campaigns=campaigns,
            tracking_repo=tracking_repo,
            suppressions=suppressions,
            mail_sender=mail_sender,
            dispatch_jobs=job_repo,
            policies=policies,
        )

        try:
            outcome = await tracking.dispatch_campaign(
                job_row.campaign_id,
                actor=job_row.requested_by,
                limit=job_row.limit,
                dry_run=bool(job_row.dry_run),
                respect_working_hours=respect_working_hours,
                before_send_commit=session.commit,
            )
            final_status = (
                "ambiguous"
                if outcome.get("ambiguous", 0) > 0
                else "completed"
            )
            await job_repo.update_dispatch_job(
                DispatchJobEntity(
                    id=job_row.id,
                    campaign_id=job_row.campaign_id,
                    requested_by=job_row.requested_by,
                    dry_run=bool(job_row.dry_run),
                    limit=job_row.limit,
                    idempotency_key=job_row.idempotency_key,
                    status=final_status,
                    attempted=outcome.get("attempted", 0),
                    sent=outcome.get("sent", 0),
                    failed=outcome.get("failed", 0),
                    ambiguous=outcome.get("ambiguous", 0),
                    skipped_suppressed=outcome.get("skipped_suppressed", 0),
                    provider=outcome.get("provider"),
                    results=outcome.get("results", []),
                    started_at=job_row.started_at,
                    finished_at=utcnow(),
                )
            )
            await session.commit()
            return {"job_id": job_id, "status": final_status, **outcome}
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            async with session_maker() as err_session:
                err_row = await err_session.get(CampaignDispatchJob, job_id)
                if err_row is not None:
                    err_row.status = "failed"
                    err_row.error_detail = str(exc)[:1000]
                    err_row.finished_at = utcnow()
                    await err_session.commit()
            logger.warning("Campaign dispatch job failed", job_id=job_id, error=str(exc))
            return {"job_id": job_id, "status": "failed", "error": str(exc)}


async def sweep_stuck_dispatch_jobs(
    session_maker: async_sessionmaker,
    *,
    stale_running_minutes: int = 15,
    stale_queued_minutes: int = 10,
) -> dict[str, int]:
    """Recover orphaned queued dispatch jobs and flag stale running jobs as ambiguous.

    Never auto-retries a stale running job because a provider may already have
    accepted an email before the worker crashed; operators reconcile AMBIGUOUS.
    """
    now = utcnow()
    running_cutoff = now - timedelta(minutes=stale_running_minutes)
    queued_cutoff = now - timedelta(minutes=stale_queued_minutes)
    flagged_ambiguous = 0
    requeued = 0

    async with session_maker() as session:
        stale_running = (
            await session.scalars(
                select(CampaignDispatchJob).where(
                    CampaignDispatchJob.status == "running",
                    CampaignDispatchJob.started_at.is_not(None),
                    CampaignDispatchJob.started_at < running_cutoff,
                )
            )
        ).all()
        for job in stale_running:
            job.status = "ambiguous"
            job.error_detail = (
                "Worker lease expired while dispatching; check send_ledger before retrying."
            )
            job.finished_at = now
            flagged_ambiguous += 1

        stale_queued = (
            await session.scalars(
                select(CampaignDispatchJob).where(
                    CampaignDispatchJob.status == "queued",
                    CampaignDispatchJob.created_at < queued_cutoff,
                )
            )
        ).all()
        writer = OutboxWriter(session)
        for job in stale_queued:
            dedupe = f"campaign.dispatch.recover:{job.campaign_id}:{job.id}:{int(now.timestamp() // 600)}"
            await writer.publish(
                event_type="campaign.dispatch_requested",
                aggregate_type="campaign",
                aggregate_id=job.campaign_id,
                payload={
                    "job_id": job.id,
                    "campaign_id": job.campaign_id,
                    "requested_by": job.requested_by,
                    "limit": job.limit,
                    "dry_run": bool(job.dry_run),
                },
                dedupe_key=dedupe,
            )
            requeued += 1

        await session.commit()
    return {"flagged_ambiguous": flagged_ambiguous, "requeued": requeued}


async def process_outbox_events(
    session_maker: async_sessionmaker,
    *,
    enqueue_fn: Callable[[int, str], None] | None = None,
) -> dict[str, int]:
    """Relay due outbox events (e.g. campaign.dispatch_requested).

    When ``enqueue_fn`` is provided (Celery worker), the broker enqueue happens
    inside the handler BEFORE ``processed_at`` is committed so broker errors
    leave the outbox row pending for retry.
    """
    inline_job_ids: list[int] = []

    async def _handle_dispatch_requested(event: OutboxEvent) -> None:
        job_id = event.payload.get("job_id")
        if not isinstance(job_id, int):
            return
        if enqueue_fn is not None:
            enqueue_fn(job_id, event.dedupe_key)
        else:
            inline_job_ids.append(job_id)

    async with session_maker() as session:
        relay = OutboxRelay(session)
        summary = await relay.process_due(
            {"campaign.dispatch_requested": _handle_dispatch_requested}
        )
        await session.commit()

    for job_id in inline_job_ids:
        await run_dispatch_job(session_maker, job_id, respect_working_hours=False)

    return summary


async def stage_and_dispatch_due_sequences(session_maker: async_sessionmaker) -> dict[str, int]:
    """Periodic tick: stage due follow-up steps for active campaigns and dispatch within working hours."""
    settings = get_settings()
    if not getattr(settings, "campaigns_v2_dispatch_enabled", True):
        return {"campaigns": 0, "sent": 0}

    async with session_maker() as session:
        active_ids = (
            await session.scalars(
                select(Campaign.id).where(Campaign.state == CampaignState.ACTIVE)
            )
        ).all()

    total_sent = 0
    for cid in active_ids:
        try:
            async with session_maker() as session:
                campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
                suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
                policies = SendingPolicyService(SqlAlchemySendingPolicyRepository(session))
                tracking = CampaignTrackingService(
                    campaigns=campaigns,
                    tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
                    suppressions=suppressions,
                    mail_sender=MailChannelManager().resolve_default(prefer_live=True),
                    dispatch_jobs=SqlAlchemyDispatchJobRepository(session),
                    policies=policies,
                )
                outcome = await tracking.dispatch_campaign(
                    cid,
                    actor="scheduler:v2",
                    limit=25,
                    dry_run=False,
                    respect_working_hours=True,
                    before_send_commit=session.commit,
                )
                await session.commit()
                total_sent += outcome.get("sent", 0)
        except Exception as exc:  # noqa: BLE001 - isolate failure per campaign
            logger.warning("Sequence dispatch failed for campaign", campaign_id=cid, error=str(exc))
    return {"campaigns": len(active_ids), "sent": total_sent}
