"""CRM manager for tracking opportunities and applications."""

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models import (
    Application,
    ApplicationHistory,
    ApplicationStatus,
    Opportunity,
    Priority,
    SentOutreach,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)


class CRMManager:
    """Manages CRM operations for outreach tracking."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_application(
        self,
        opportunity_id: int,
        status: ApplicationStatus = ApplicationStatus.SAVED,
        notes: str | None = None,
        priority: Priority = Priority.MEDIUM,
    ) -> Application:
        """Create new application tracking entry."""
        application = Application(
            opportunity_id=opportunity_id, status=status, notes=notes, priority=priority
        )
        self.db.add(application)
        await self.db.flush()

        history = ApplicationHistory(
            application_id=application.id, to_status=status, notes="Application created"
        )
        self.db.add(history)
        await self.db.commit()

        logger.info(
            "Application created", application_id=application.id, opportunity_id=opportunity_id
        )
        return application

    async def update_status(
        self,
        application_id: int,
        new_status: ApplicationStatus,
        changed_by: str | None = None,
        notes: str | None = None,
    ) -> Application:
        """Update application status with history tracking."""
        result = await self.db.execute(select(Application).where(Application.id == application_id))
        application = result.scalar_one_or_none()
        if not application:
            raise ValueError(f"Application {application_id} not found")

        old_status = application.status
        application.status = new_status
        if new_status == ApplicationStatus.APPLIED:
            application.applied_at = datetime.utcnow()

        history = ApplicationHistory(
            application_id=application_id,
            from_status=old_status,
            to_status=new_status,
            changed_by=changed_by,
            notes=notes or f"Status changed from {old_status} to {new_status}",
        )
        self.db.add(history)
        await self.db.commit()

        logger.info(
            "Application status updated",
            application_id=application_id,
            from_status=old_status,
            to_status=new_status,
        )
        return application

    async def set_reminder(
        self, application_id: int, reminder_date: date, notes: str | None = None
    ) -> Application:
        """Set follow-up reminder."""
        result = await self.db.execute(select(Application).where(Application.id == application_id))
        application = result.scalar_one_or_none()
        if not application:
            raise ValueError(f"Application {application_id} not found")

        application.reminder_date = reminder_date
        if notes:
            application.notes = f"{application.notes or ''}\nReminder: {notes}"
        await self.db.commit()
        return application

    async def get_applications(
        self,
        status: ApplicationStatus | None = None,
        priority: Priority | None = None,
        overdue: bool = False,
    ) -> list[Application]:
        """Get applications with filters."""
        query = select(Application).join(Opportunity)
        if status:
            query = query.where(Application.status == status)
        if priority:
            query = query.where(Application.priority == priority)
        if overdue:
            query = query.where(
                and_(
                    Application.reminder_date <= date.today(),
                    Application.status.not_in(
                        [
                            ApplicationStatus.ACCEPTED,
                            ApplicationStatus.REJECTED,
                            ApplicationStatus.WITHDRAWN,
                        ]
                    ),
                )
            )
        result = await self.db.execute(query)
        return result.scalars().all()

    async def get_dashboard_stats(self) -> dict[str, Any]:
        """Get CRM dashboard statistics."""
        stats = {"total": 0, "by_status": {}, "by_priority": {}, "overdue": 0, "this_week": 0}

        result = await self.db.execute(select(Application))
        stats["total"] = len(result.scalars().all())

        for status in ApplicationStatus:
            result = await self.db.execute(select(Application).where(Application.status == status))
            stats["by_status"][status.value] = len(result.scalars().all())

        for priority in Priority:
            result = await self.db.execute(
                select(Application).where(Application.priority == priority)
            )
            stats["by_priority"][priority.value] = len(result.scalars().all())

        result = await self.db.execute(
            select(Application).where(
                and_(
                    Application.reminder_date <= date.today(),
                    Application.status.not_in(
                        [ApplicationStatus.ACCEPTED, ApplicationStatus.REJECTED]
                    ),
                )
            )
        )
        stats["overdue"] = len(result.scalars().all())

        week_end = date.today() + timedelta(days=7)
        result = await self.db.execute(
            select(Application).where(
                and_(
                    Application.reminder_date <= week_end, Application.reminder_date >= date.today()
                )
            )
        )
        stats["this_week"] = len(result.scalars().all())

        return stats

    async def track_sent_outreach(
        self,
        template_id: int | None,
        recipient_type: str,
        recipient_id: int,
        recipient_email: str,
        subject: str,
        body: str,
    ) -> SentOutreach:
        """Track sent outreach."""
        outreach = SentOutreach(
            template_id=template_id,
            recipient_type=recipient_type,
            recipient_id=recipient_id,
            recipient_email=recipient_email,
            subject=subject,
            body=body,
            status="sent",
            sent_at=datetime.utcnow(),
        )
        self.db.add(outreach)
        await self.db.commit()
        return outreach
