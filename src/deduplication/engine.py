"""Deduplication engine for removing duplicate records."""

from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.connection import AsyncSessionLocal
from src.database.models import DuplicateRecord, Investor, Opportunity, Startup
from src.utils.logging import get_logger
from src.utils.validators import normalize_domain, normalize_email

logger = get_logger(__name__)


class DeduplicationEngine:
    """Engine for detecting and merging duplicate records."""

    def __init__(self, similarity_threshold: float = 0.85):
        self.similarity_threshold = similarity_threshold

    async def deduplicate_all(self) -> dict[str, Any]:
        """Run deduplication on all entity types."""
        return {
            "opportunities": await self.deduplicate_opportunities(),
            "investors": await self.deduplicate_investors(),
            "startups": await self.deduplicate_startups(),
        }

    async def deduplicate_opportunities(self) -> dict[str, int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Opportunity))
            opportunities = result.scalars().all()
            merged = 0
            seen_domains = {}
            for opp in opportunities:
                domain = self._extract_domain(opp.website)
                if domain in seen_domains:
                    existing = seen_domains[domain]
                    if self._calculate_similarity(opp, existing) >= self.similarity_threshold:
                        await self._merge_opportunities(db, existing, opp)
                        merged += 1
                else:
                    seen_domains[domain] = opp
            await db.commit()
            return {"merged": merged, "total": len(opportunities)}

    async def deduplicate_investors(self) -> dict[str, int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Investor))
            investors = result.scalars().all()
            merged = 0
            seen_domains = {}
            for inv in investors:
                domain = self._extract_domain(inv.website)
                if domain in seen_domains:
                    existing = seen_domains[domain]
                    if self._calculate_similarity(inv, existing) >= self.similarity_threshold:
                        await self._merge_investors(db, existing, inv)
                        merged += 1
                else:
                    seen_domains[domain] = inv
            await db.commit()
            return {"merged": merged, "total": len(investors)}

    async def deduplicate_startups(self) -> dict[str, int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Startup))
            startups = result.scalars().all()
            merged = 0
            seen_domains = {}
            for startup in startups:
                domain = self._extract_domain(startup.website)
                if domain in seen_domains:
                    existing = seen_domains[domain]
                    if self._calculate_similarity(startup, existing) >= self.similarity_threshold:
                        await self._merge_startups(db, existing, startup)
                        merged += 1
                else:
                    seen_domains[domain] = startup
            await db.commit()
            return {"merged": merged, "total": len(startups)}

    def _extract_domain(self, url: str | None) -> str:
        if not url:
            return ""
        return normalize_domain(url)

    def _calculate_similarity(self, obj1: Any, obj2: Any) -> float:
        scores = []
        name1 = getattr(obj1, "name", "").lower()
        name2 = getattr(obj2, "name", "").lower()
        scores.append(SequenceMatcher(None, name1, name2).ratio())

        domain1 = self._extract_domain(getattr(obj1, "website", None))
        domain2 = self._extract_domain(getattr(obj2, "website", None))
        if domain1 and domain2:
            scores.append(1.0 if domain1 == domain2 else 0.0)

        email1 = getattr(obj1, "email", "") or ""
        email2 = getattr(obj2, "email", "") or ""
        if email1 and email2:
            scores.append(1.0 if normalize_email(email1) == normalize_email(email2) else 0.0)

        desc1 = getattr(obj1, "description", "") or ""
        desc2 = getattr(obj2, "description", "") or ""
        if desc1 and desc2:
            scores.append(SequenceMatcher(None, desc1, desc2).ratio())

        return sum(scores) / len(scores) if scores else 0.0

    async def _merge_opportunities(
        self, db: AsyncSession, canonical: Opportunity, duplicate: Opportunity
    ) -> None:
        if not canonical.description and duplicate.description:
            canonical.description = duplicate.description
        if not canonical.funding_amount and duplicate.funding_amount:
            canonical.funding_amount = duplicate.funding_amount
        if not canonical.email and duplicate.email:
            canonical.email = duplicate.email
        if not canonical.application_url and duplicate.application_url:
            canonical.application_url = duplicate.application_url
        canonical.sectors = list(set(canonical.sectors + duplicate.sectors))
        duplicate.is_active = False
        db.add(
            DuplicateRecord(
                entity_type="opportunity",
                canonical_id=canonical.id,
                duplicate_id=duplicate.id,
                similarity_score=self._calculate_similarity(canonical, duplicate),
                status="merged",
            )
        )
        logger.info("Merged opportunities", canonical=canonical.id, duplicate=duplicate.id)

    async def _merge_investors(
        self, db: AsyncSession, canonical: Investor, duplicate: Investor
    ) -> None:
        if not canonical.investment_thesis and duplicate.investment_thesis:
            canonical.investment_thesis = duplicate.investment_thesis
        if not canonical.ticket_size_min and duplicate.ticket_size_min:
            canonical.ticket_size_min = duplicate.ticket_size_min
        if not canonical.ticket_size_max and duplicate.ticket_size_max:
            canonical.ticket_size_max = duplicate.ticket_size_max
        canonical.sectors = list(set(canonical.sectors + duplicate.sectors))
        duplicate.is_active = False
        db.add(
            DuplicateRecord(
                entity_type="investor",
                canonical_id=canonical.id,
                duplicate_id=duplicate.id,
                similarity_score=self._calculate_similarity(canonical, duplicate),
                status="merged",
            )
        )

    async def _merge_startups(
        self, db: AsyncSession, canonical: Startup, duplicate: Startup
    ) -> None:
        if not canonical.technology and duplicate.technology:
            canonical.technology = duplicate.technology
        if not canonical.funding_total and duplicate.funding_total:
            canonical.funding_total = duplicate.funding_total
        canonical.founders = list(set(canonical.founders + duplicate.founders))
        canonical.investors = list(set(canonical.investors + duplicate.investors))
        duplicate.is_active = False
        db.add(
            DuplicateRecord(
                entity_type="startup",
                canonical_id=canonical.id,
                duplicate_id=duplicate.id,
                similarity_score=self._calculate_similarity(canonical, duplicate),
                status="merged",
            )
        )
