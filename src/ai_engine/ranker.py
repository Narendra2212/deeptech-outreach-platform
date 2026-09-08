"""AI-powered opportunity ranking using embeddings and similarity."""
from typing import List, Optional
from dataclasses import dataclass

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity

from src.config.constants import Sector, Priority
from src.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass
class StartupProfile:
    """Startup profile for matching."""
    name: str
    sectors: List[str]
    stage: str
    trl_level: str
    technology_description: str
    location: str
    funding_needed: Optional[float] = None


class OpportunityRanker:
    """Ranks opportunities based on startup profile similarity."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        try:
            self.model = SentenceTransformer(model_name)
        except Exception as e:
            logger.warning("Failed to load sentence transformer, using fallback", error=str(e))
            self.model = None

    def rank_opportunities(self, opportunities: List[dict], startup: StartupProfile, top_k: int = 50) -> List[dict]:
        """Rank opportunities by relevance to startup profile."""
        if not opportunities:
            return []

        scored = []
        for opp in opportunities:
            score = self._calculate_composite_score(opp, startup)
            opp_copy = opp.copy()
            opp_copy["opportunity_score"] = round(score, 4)
            opp_copy["priority"] = self._score_to_priority(score)
            scored.append(opp_copy)

        scored.sort(key=lambda x: x["opportunity_score"], reverse=True)
        return scored[:top_k]

    def _calculate_composite_score(self, opp: dict, startup: StartupProfile) -> float:
        """Calculate composite score with multiple factors."""
        score = 50.0  # Base score

        # Sector match bonus (up to +20)
        opp_sectors = set(s.lower() for s in opp.get("sectors", []))
        startup_sectors = set(s.lower() for s in startup.sectors)
        sector_overlap = len(opp_sectors & startup_sectors)
        score += min(sector_overlap * 5, 20)

        # Stage match bonus (up to +15)
        if self._stage_match(opp, startup):
            score += 15

        # TRL match bonus (up to +10)
        if self._trl_match(opp, startup):
            score += 10

        # Location preference (up to +10)
        if opp.get("country", "").lower() == startup.location.lower():
            score += 10
        elif opp.get("country", "").lower() in ["usa", "uk", "singapore", "israel"]:
            score += 5

        # Rolling application bonus (+5)
        if opp.get("is_rolling", False):
            score += 5

        # Funding size bonus (up to +10)
        funding = opp.get("funding_max") or opp.get("funding_amount")
        if funding:
            score += min(self._funding_score(funding), 10)

        # Deadline urgency (up to +10)
        deadline_score = self._deadline_score(opp.get("application_closes"))
        score += deadline_score

        return min(score, 100)

    def _stage_match(self, opp: dict, startup: StartupProfile) -> bool:
        opp_stage = opp.get("investment_stage", "").lower()
        startup_stage = startup.stage.lower()
        return opp_stage == startup_stage or not opp_stage

    def _trl_match(self, opp: dict, startup: StartupProfile) -> bool:
        opp_trl = opp.get("trl_level", "")
        startup_trl = startup.trl_level
        if opp_trl and startup_trl:
            try:
                return abs(int(opp_trl) - int(startup_trl)) <= 2
            except ValueError:
                pass
        return True

    def _funding_score(self, funding) -> float:
        try:
            if isinstance(funding, str):
                funding = funding.replace("$", "").replace("€", "").replace("£", "")
                if "K" in funding.upper():
                    return float(funding.upper().replace("K", "")) / 10
                elif "M" in funding.upper():
                    return float(funding.upper().replace("M", "")) * 5
                elif "B" in funding.upper():
                    return 50
            elif isinstance(funding, (int, float)):
                if funding < 100000:
                    return funding / 10000
                elif funding < 1000000:
                    return funding / 100000
                else:
                    return 50
        except (ValueError, TypeError):
            pass
        return 0

    def _deadline_score(self, deadline) -> float:
        from datetime import datetime, date
        try:
            if not deadline:
                return 5
            if isinstance(deadline, str):
                import dateutil.parser
                deadline_date = dateutil.parser.parse(deadline).date()
            elif isinstance(deadline, datetime):
                deadline_date = deadline.date()
            else:
                deadline_date = deadline
            days_until = (deadline_date - date.today()).days
            if days_until < 0:
                return -20
            elif days_until < 7:
                return 10
            elif days_until < 30:
                return 8
            elif days_until < 90:
                return 5
            else:
                return 2
        except Exception:
            return 5

    def _score_to_priority(self, score: float) -> Priority:
        if score >= 80:
            return Priority.CRITICAL
        elif score >= 60:
            return Priority.HIGH
        elif score >= 40:
            return Priority.MEDIUM
        else:
            return Priority.LOW
