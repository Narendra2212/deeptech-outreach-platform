"""Opportunity scoring utilities."""
from typing import Dict, Any
from datetime import datetime, date

from src.utils.logging import get_logger

logger = get_logger(__name__)


class OpportunityScorer:
    """Additional scoring logic for opportunities."""

    @staticmethod
    def calculate_acceptance_probability(opp: Dict[str, Any]) -> float:
        """Estimate acceptance probability based on historical factors."""
        score = 0.5  # Base probability

        # Factors that increase probability
        if opp.get("is_rolling", False):
            score += 0.1
        if opp.get("funding_max", 0) and opp.get("funding_max", 0) < 100000:
            score += 0.1
        if opp.get("equity_percentage", 0) and opp.get("equity_percentage", 0) < 10:
            score += 0.1

        # Factors that decrease probability
        if opp.get("application_closes"):
            try:
                import dateutil.parser
                deadline = dateutil.parser.parse(str(opp["application_closes"])).date()
                days_left = (deadline - date.today()).days
                if days_left < 7:
                    score -= 0.2
            except Exception:
                pass

        return max(0.0, min(1.0, score))

    @staticmethod
    def calculate_investor_relevance(investor: Dict[str, Any], startup_sectors: list) -> float:
        """Calculate investor relevance score."""
        investor_sectors = set(s.lower() for s in investor.get("sectors", []))
        startup_sectors = set(s.lower() for s in startup_sectors)

        overlap = len(investor_sectors & startup_sectors)
        total = len(investor_sectors | startup_sectors)

        return overlap / total if total > 0 else 0.0
