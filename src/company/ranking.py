"""Ranking opportunities against the company as it is recorded, not an example."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_engine.ranker import OpportunityRanker, StartupProfile
from src.company.profile import load_profile
from src.config.constants import OpportunityType
from src.config.settings import Settings
from src.database.models import Opportunity
from src.grants.applications import assess

_RANKED_ON = (
    "id", "name", "opportunity_type", "sectors", "country", "description", "funding_amount",
    "funding_max", "application_closes", "is_rolling", "investment_stage", "trl_level",
)  # fmt: skip


async def rank_all(session: AsyncSession, settings: Settings) -> int:
    """Score every opportunity. Grants use the grant rules; the rest the general ones."""
    profile = await load_profile(session, settings)
    rows = list(await session.scalars(select(Opportunity)))
    others = {}
    for row in rows:
        if row.opportunity_type == OpportunityType.GRANT:
            row.opportunity_score = assess(row, settings, profile).score
        else:
            others[row.id] = row
    if others:
        startup = StartupProfile(
            name=profile.value("legal_name", settings.company_name),
            sectors=profile.value("sectors", []),
            stage=profile.value("stage", ""),
            trl_level=str(profile.value("trl") or ""),
            technology_description=profile.value("product", ""),
            location=profile.value("country", ""),
        )
        for item in OpportunityRanker().rank_opportunities(
            [{name: getattr(row, name) for name in _RANKED_ON} for row in others.values()],
            startup,
            top_k=len(others),
        ):
            row = others[item["id"]]
            row.opportunity_score, row.priority = item["opportunity_score"], item["priority"]
    await session.flush()
    return len(rows)
