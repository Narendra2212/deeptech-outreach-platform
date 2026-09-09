"""Unit tests for AI ranker."""

import pytest

from src.ai_engine.ranker import OpportunityRanker, StartupProfile
from src.config.constants import Priority


class TestOpportunityRanker:
    @pytest.fixture
    def ranker(self):
        return OpportunityRanker()

    @pytest.fixture
    def startup_profile(self):
        return StartupProfile(
            name="Test Startup",
            sectors=["drone", "ai"],
            stage="seed",
            trl_level="5",
            technology_description="Autonomous drone inspection",
            location="india",
            funding_needed=500000,
        )

    def test_rank_opportunities(self, ranker, startup_profile):
        opportunities = [
            {
                "id": 1,
                "name": "Drone Accelerator",
                "opportunity_type": "accelerator",
                "sectors": ["drone", "ai"],
                "country": "india",
                "description": "Top drone accelerator",
                "funding_amount": "$50K",
                "funding_max": 50000,
                "application_closes": None,
                "is_rolling": True,
                "investment_stage": "seed",
                "trl_level": "5",
            },
            {
                "id": 2,
                "name": "Generic Grant",
                "opportunity_type": "grant",
                "sectors": ["fintech"],
                "country": "usa",
                "description": "Fintech grant",
                "funding_amount": "$100K",
                "funding_max": 100000,
                "application_closes": None,
                "is_rolling": False,
                "investment_stage": None,
                "trl_level": None,
            },
        ]

        results = ranker.rank_opportunities(opportunities, startup_profile)
        assert len(results) == 2
        assert results[0]["id"] == 1  # Drone accelerator should rank higher
        assert results[0]["opportunity_score"] > results[1]["opportunity_score"]

    def test_empty_opportunities(self, ranker, startup_profile):
        results = ranker.rank_opportunities([], startup_profile)
        assert results == []

    def test_score_to_priority(self, ranker):
        assert ranker._score_to_priority(85) == Priority.CRITICAL
        assert ranker._score_to_priority(70) == Priority.HIGH
        assert ranker._score_to_priority(50) == Priority.MEDIUM
        assert ranker._score_to_priority(30) == Priority.LOW
