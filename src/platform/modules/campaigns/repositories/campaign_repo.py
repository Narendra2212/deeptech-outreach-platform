"""SQLAlchemy repository for Campaign aggregate roots and sequence steps."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.outreach.models import (
    Audience,
    Campaign,
    CampaignRecipient,
    CampaignState,
    CampaignStep,
)
from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    CampaignStepVO,
)


class SqlAlchemyCampaignRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: Campaign) -> CampaignEntity:
        return CampaignEntity(
            id=row.id,
            name=row.name,
            audience=row.audience.value,  # type: ignore[arg-type]
            sender_name=row.sender_name,
            created_by=row.created_by,
            state=row.state.value,  # type: ignore[arg-type]
            daily_limit=row.daily_limit,
            round_id=row.round_id,
            then_nurture=row.then_nurture,
            paused_reason=row.paused_reason,
            approved_by=row.approved_by,
            started_at=row.started_at,
            brief=row.brief,
            steps=[
                CampaignStepVO(
                    position=s.position,
                    wait_days=s.wait_days,
                    subject=s.subject,
                    body=s.body,
                )
                for s in sorted(row.steps, key=lambda x: x.position)
            ],
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list_campaigns(
        self,
        *,
        audiences: list[AudienceType] | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor: int | None = None,
    ) -> tuple[list[CampaignEntity], int]:
        if audiences is not None and len(audiences) == 0:
            return [], 0

        count_stmt = select(func.count()).select_from(Campaign)
        query_stmt = select(Campaign)
        if audiences is not None:
            enum_audiences = [Audience(a) for a in audiences]
            count_stmt = count_stmt.where(Campaign.audience.in_(enum_audiences))
            query_stmt = query_stmt.where(Campaign.audience.in_(enum_audiences))

        total = (await self._session.scalar(count_stmt)) or 0

        if cursor is not None:
            query_stmt = (
                query_stmt.where(Campaign.id < cursor)
                .order_by(Campaign.id.desc())
                .limit(limit)
            )
        else:
            query_stmt = (
                query_stmt.order_by(Campaign.id.desc())
                .limit(limit)
                .offset(offset)
            )

        result = await self._session.scalars(query_stmt)
        return [self._to_entity(r) for r in result.all()], int(total)

    async def get_by_id(self, campaign_id: int) -> CampaignEntity | None:
        row = await self._session.get(Campaign, campaign_id)
        return self._to_entity(row) if row else None

    async def save(self, entity: CampaignEntity) -> CampaignEntity:
        if entity.id is None:
            row = Campaign(
                name=entity.name,
                audience=Audience(entity.audience),
                round_id=entity.round_id,
                state=CampaignState(entity.state),
                sender_name=entity.sender_name,
                daily_limit=entity.daily_limit,
                paused_reason=entity.paused_reason,
                created_by=entity.created_by,
                approved_by=entity.approved_by,
                started_at=entity.started_at,
                then_nurture=entity.then_nurture,
                brief=entity.brief,
                steps=[
                    CampaignStep(
                        position=s.position,
                        wait_days=s.wait_days,
                        subject=s.subject,
                        body=s.body,
                    )
                    for s in entity.steps
                ],
            )
            self._session.add(row)
        else:
            row = await self._session.get(Campaign, entity.id)
            if row is None:
                raise LookupError(f"Campaign {entity.id} missing on save")
            row.name = entity.name
            row.state = CampaignState(entity.state)
            row.sender_name = entity.sender_name
            row.daily_limit = entity.daily_limit
            row.paused_reason = entity.paused_reason
            row.approved_by = entity.approved_by
            row.started_at = entity.started_at
            row.then_nurture = entity.then_nurture
            row.brief = entity.brief
            row.steps = [
                CampaignStep(
                    position=s.position,
                    wait_days=s.wait_days,
                    subject=s.subject,
                    body=s.body,
                )
                for s in entity.steps
            ]
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_entity(row)

    async def save_recipient_drafts(
        self,
        campaign_id: int,
        drafts_by_recipient: dict[int, list[dict]],
        *,
        written_by: str,
    ) -> int:
        if not drafts_by_recipient:
            return 0
        rec_rows = (
            await self._session.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.campaign_id == campaign_id,
                    CampaignRecipient.id.in_(list(drafts_by_recipient.keys())),
                )
            )
        ).all()
        updated = 0
        for row in rec_rows:
            messages = drafts_by_recipient.get(row.id)
            if messages is None:
                continue
            problems = [
                issue["detail"]
                for msg in messages
                for issue in msg.get("issues", [])
                if issue.get("severity") == "block"
            ]
            row.own_text = [{"subject": m.get("subject"), "body": m.get("body", "")} for m in messages]
            row.own_text_by = written_by
            row.own_text_problem = "; ".join(problems) if problems else None
            updated += 1
        await self._session.flush()
        return updated
