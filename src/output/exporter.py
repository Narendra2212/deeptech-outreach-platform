"""Data export functionality."""

import io
from datetime import datetime
from typing import Any

import pandas as pd
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.crm.directory import safe_cell
from src.database.models import Investor, Opportunity, Startup
from src.utils.logging import get_logger

logger = get_logger(__name__)


class DataExporter:
    """Export data in various formats."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def export_opportunities(self) -> list[dict[str, Any]]:
        result = await self.db.execute(select(Opportunity).where(Opportunity.is_active))
        return [
            {
                "id": o.id,
                "name": o.name,
                "type": o.opportunity_type,
                "sectors": ", ".join(o.sectors),
                "country": o.country,
                "city": o.city,
                "website": o.website,
                "application_url": o.application_url,
                "description": o.description,
                "eligibility": o.eligibility,
                "requirements": o.requirements,
                "funding_amount": o.funding_amount,
                "funding_min": o.funding_min,
                "funding_max": o.funding_max,
                "equity_percentage": o.equity_percentage,
                "investment_stage": o.investment_stage,
                "trl_level": o.trl_level,
                "program_duration": o.program_duration,
                "application_opens": o.application_opens,
                "application_closes": o.application_closes,
                "is_rolling": o.is_rolling,
                "email": o.email,
                "phone": o.phone,
                "linkedin_url": o.linkedin_url,
                "twitter_url": o.twitter_url,
                "contact_form_url": o.contact_form_url,
                "public_email": o.public_email,
                "opportunity_score": o.opportunity_score,
                "priority": o.priority,
                "notes": o.notes,
                "last_scraped_at": o.last_scraped_at,
            }
            for o in result.scalars().all()
        ]

    async def export_investors(self) -> list[dict[str, Any]]:
        result = await self.db.execute(select(Investor).where(Investor.is_active))
        return [
            {
                "id": i.id,
                "name": i.name,
                "investor_type": i.investor_type,
                "sectors": ", ".join(i.sectors),
                "investment_thesis": i.investment_thesis,
                "country": i.country,
                "city": i.city,
                "website": i.website,
                "ticket_size_min": i.ticket_size_min,
                "ticket_size_max": i.ticket_size_max,
                "ticket_currency": i.ticket_currency,
                "investment_stages": ", ".join(i.investment_stages or []),
                "aum": i.aum,
                "email": i.email,
                "linkedin_url": i.linkedin_url,
                "twitter_url": i.twitter_url,
                "portfolio": ", ".join(i.portfolio or []),
                "relevance_score": i.relevance_score,
                "priority": i.priority,
            }
            for i in result.scalars().all()
        ]

    async def export_startups(self) -> list[dict[str, Any]]:
        result = await self.db.execute(select(Startup))
        return [
            {
                "id": s.id,
                "name": s.name,
                "sectors": ", ".join(s.sectors),
                "technology": s.technology,
                "country": s.country,
                "city": s.city,
                "website": s.website,
                "linkedin_url": s.linkedin_url,
                "funding_total": s.funding_total,
                "funding_stage": s.funding_stage,
                "founded_year": s.founded_year,
                "employees": s.employees,
                "founders": ", ".join(s.founders or []),
                "investors": ", ".join(s.investors or []),
                "description": s.description,
            }
            for s in result.scalars().all()
        ]

    async def to_csv(self, data: list[dict[str, Any]]) -> StreamingResponse:
        if not data:
            return StreamingResponse(
                io.StringIO(),
                media_type="text/csv",
                headers={"Content-Disposition": "attachment; filename=empty.csv"},
            )
        df = pd.DataFrame(data).map(safe_cell)
        output = io.StringIO()
        df.to_csv(output, index=False)
        output.seek(0)
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode()),
            media_type="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename=export_{datetime.now().strftime('%Y%m%d')}.csv"
            },
        )

    async def to_excel(self, data: list[dict[str, Any]]) -> StreamingResponse:
        if not data:
            return StreamingResponse(
                io.BytesIO(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        df = pd.DataFrame(data).map(safe_cell)
        output = io.BytesIO()
        df.to_excel(output, index=False, engine="openpyxl")
        output.seek(0)
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f"attachment; filename=export_{datetime.now().strftime('%Y%m%d')}.xlsx"
            },
        )
