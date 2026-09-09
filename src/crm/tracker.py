"""Application tracking utilities."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models import Application, ApplicationStatus, Opportunity
from src.utils.logging import get_logger

logger = get_logger(__name__)


class ApplicationTracker:
    """Tracks application deadlines and follow-ups."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_upcoming_deadlines(self, days: int = 14) -> list[dict[str, Any]]:
        """Get applications with upcoming deadlines."""
        deadline = date.today() + timedelta(days=days)

        result = await self.db.execute(
            select(Application, Opportunity)
            .join(Opportunity)
            .where(
                and_(
                    Opportunity.application_closes <= deadline,
                    Opportunity.application_closes >= date.today(),
                    Application.status.in_([ApplicationStatus.SAVED, ApplicationStatus.DISCOVERED]),
                )
            )
        )

        return [
            {
                "application_id": app.id,
                "opportunity_name": opp.name,
                "deadline": opp.application_closes,
                "days_left": (
                    (opp.application_closes - date.today()).days if opp.application_closes else None
                ),
                "status": app.status,
            }
            for app, opp in result.all()
        ]

    async def get_follow_ups_needed(self) -> list[dict[str, Any]]:
        """Get applications needing follow-up."""
        result = await self.db.execute(
            select(Application, Opportunity)
            .join(Opportunity)
            .where(
                and_(
                    Application.follow_up_date <= date.today(),
                    Application.status == ApplicationStatus.FOLLOW_UP,
                )
            )
        )

        return [
            {
                "application_id": app.id,
                "opportunity_name": opp.name,
                "follow_up_date": app.follow_up_date,
                "notes": app.notes,
            }
            for app, opp in result.all()
        ]

    async def get_weekly_summary(self) -> dict[str, Any]:
        """Get weekly activity summary."""
        week_start = date.today() - timedelta(days=7)

        # New applications this week
        new_apps = await self.db.execute(
            select(Application).where(Application.created_at >= week_start)
        )

        # Status changes this week
        from src.database.models import ApplicationHistory

        status_changes = await self.db.execute(
            select(ApplicationHistory).where(ApplicationHistory.created_at >= week_start)
        )

        # Upcoming deadlines
        upcoming = await self.get_upcoming_deadlines(days=7)

        return {
            "week_start": week_start.isoformat(),
            "new_applications": len(new_apps.scalars().all()),
            "status_changes": len(status_changes.scalars().all()),
            "upcoming_deadlines": upcoming,
            "total_active": len(
                (
                    await self.db.execute(
                        select(Application).where(
                            Application.status.not_in(
                                [
                                    ApplicationStatus.ACCEPTED,
                                    ApplicationStatus.REJECTED,
                                    ApplicationStatus.WITHDRAWN,
                                ]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            ),
        }
