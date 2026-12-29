"""Worker job handlers for v2 email campaigns (outbox + async dispatch)."""

from __future__ import annotations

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
from src.platform.outbox.relay import OutboxRelay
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


async def process_outbox_events(session_maker: async_sessionmaker) -> dict[str, int]:
    """Relay due outbox events (e.g. campaign.dispatch_requested)."""
    enqueued_job_ids: list[int] = []

    async def _handle_dispatch_requested(event: OutboxEvent) -> None:
        job_id = event.payload.get("job_id")
        if isinstance(job_id, int):
            enqueued_job_ids.append(job_id)

    async with session_maker() as session:
        relay = OutboxRelay(session)
        summary = await relay.process_due(
            {"campaign.dispatch_requested": _handle_dispatch_requested}
        )
        await session.commit()

    for job_id in enqueued_job_ids:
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
    return {"campaigns": len(active_ids), "sent": total_sent}
