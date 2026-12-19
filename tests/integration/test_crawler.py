"""Integration tests for the crawler.

These crawl the live internet. They are marked ``slow`` and deselected by
default (see ``addopts`` in ``pyproject.toml``), because a plain ``pytest`` run
would otherwise hang on network I/O instead of reporting a result.

Run them deliberately::

    python -m pytest -m slow tests/integration/test_crawler.py
"""

import pytest

from src.crawler.engine import CrawlerEngine


class TestCrawlerEngine:
    @pytest.fixture
    def engine(self):
        return CrawlerEngine()

    @pytest.mark.slow
    @pytest.mark.asyncio
    async def test_crawl_opportunities(self, engine):
        result = await engine.crawl_opportunities(
            sectors=["ai"], countries=["usa"], opportunity_types=["accelerator"]
        )
        assert "status" in result
        assert result["status"] == "completed"

    @pytest.mark.slow
    @pytest.mark.asyncio
    async def test_crawl_investors(self, engine):
        result = await engine.crawl_investors(sectors=["ai"], countries=["usa"])
        assert "status" in result
