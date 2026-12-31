"""SQLAlchemy repository for async CampaignDispatchJob & atomic Outbox publication."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.types import utcnow
from src.platform.errors import ValidationError
from src.platform.modules.campaigns.domain import DispatchJobEntity
from src.platform.outbox.models import CampaignDispatchJob
from src.platform.outbox.relay import OutboxWriter


class SqlAlchemyDispatchJobRepository:
    """Persists async campaign dispatch jobs and writes outbox events atomically."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._outbox = OutboxWriter(session)

    @staticmethod
    def _to_entity(row: CampaignDispatchJob) -> DispatchJobEntity:
        return DispatchJobEntity(
            id=row.id,
            campaign_id=row.campaign_id,
            requested_by=row.requested_by,
            dry_run=bool(row.dry_run),
            limit=row.limit,
            idempotency_key=row.idempotency_key,
            status=row.status,  # type: ignore[arg-type]
            attempted=row.attempted,
            sent=row.sent,
            failed=row.failed,
            ambiguous=row.ambiguous,
            skipped_suppressed=row.skipped_suppressed,
            provider=row.provider,
            error_detail=row.error_detail,
            results=list(row.results or []),
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
        )

    async def enqueue_dispatch_job(
        self,
        *,
        campaign_id: int,
        requested_by: str,
        limit: int,
        dry_run: bool,
        idempotency_key: str | None = None,
    ) -> tuple[DispatchJobEntity, str]:
        def _assert_same_payload(existing_row: CampaignDispatchJob) -> None:
            if existing_row.limit != limit or bool(existing_row.dry_run) != bool(dry_run):
                raise ValidationError(
                    "Idempotency-Key was already used with a different dispatch payload "
                    f"(limit={existing_row.limit}, dry_run={bool(existing_row.dry_run)})."
                )

        if idempotency_key:
            existing = await self._session.scalar(
                select(CampaignDispatchJob).where(
                    CampaignDispatchJob.campaign_id == campaign_id,
                    CampaignDispatchJob.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                _assert_same_payload(existing)
                dedupe = f"campaign.dispatch:{campaign_id}:{existing.id}"
                return self._to_entity(existing), dedupe

        row = CampaignDispatchJob(
            campaign_id=campaign_id,
            requested_by=requested_by,
            idempotency_key=idempotency_key,
            dry_run=dry_run,
            limit=limit,
            status="queued",
            results=[],
            created_at=utcnow(),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError:
            if idempotency_key:
                raced = await self._session.scalar(
                    select(CampaignDispatchJob).where(
                        CampaignDispatchJob.campaign_id == campaign_id,
                        CampaignDispatchJob.idempotency_key == idempotency_key,
                    )
                )
                if raced is not None:
                    _assert_same_payload(raced)
                    dedupe = f"campaign.dispatch:{campaign_id}:{raced.id}"
                    return self._to_entity(raced), dedupe
            raise

        dedupe = f"campaign.dispatch:{campaign_id}:{row.id}"
        await self._outbox.publish(
            event_type="campaign.dispatch_requested",
            aggregate_type="campaign",
            aggregate_id=campaign_id,
            payload={
                "job_id": row.id,
                "campaign_id": campaign_id,
                "requested_by": requested_by,
                "limit": limit,
                "dry_run": dry_run,
            },
            dedupe_key=dedupe,
        )
        await self._session.flush()
        return self._to_entity(row), dedupe

    async def get_dispatch_job(
        self, campaign_id: int, job_id: int
    ) -> DispatchJobEntity | None:
        row = await self._session.get(CampaignDispatchJob, job_id)
        if row is None or row.campaign_id != campaign_id:
            return None
        return self._to_entity(row)

    async def list_dispatch_jobs(
        self, campaign_id: int, *, limit: int = 20
    ) -> list[DispatchJobEntity]:
        rows = (
            await self._session.scalars(
                select(CampaignDispatchJob)
                .where(CampaignDispatchJob.campaign_id == campaign_id)
                .order_by(CampaignDispatchJob.created_at.desc())
                .limit(limit)
            )
        ).all()
        return [self._to_entity(r) for r in rows]

    async def update_dispatch_job(self, job: DispatchJobEntity) -> None:
        if job.id is None:
            return
        row = await self._session.get(CampaignDispatchJob, job.id)
        if row is None:
            return
        row.status = job.status
        row.attempted = job.attempted
        row.sent = job.sent
        row.failed = job.failed
        row.ambiguous = job.ambiguous
        row.skipped_suppressed = job.skipped_suppressed
        row.provider = job.provider
        row.error_detail = job.error_detail
        row.results = job.results
        row.started_at = job.started_at
        row.finished_at = job.finished_at
        await self._session.flush()
