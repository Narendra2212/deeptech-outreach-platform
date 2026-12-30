"""Unit tests for active free-tier search providers (Tavily, SerpAPI, DuckDuckGo)."""

from __future__ import annotations

import pytest

from apps.agent_service.workflows.discovery_service import (
    HttpxWebFetcher,
    _decode_ddg_href,
)
from src.config.settings import get_settings
from src.search_engines.manager import LicensedSearch, SearchEngineManager


def test_ddg_redirect_url_unwrapping():
    raw = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fspecialeinvest.com%2Fthesis&rut=abc"
    assert _decode_ddg_href(raw) == "https://specialeinvest.com/thesis"
    assert _decode_ddg_href("https://blume.vc") == "https://blume.vc"


def test_search_engine_manager_uses_tavily_serpapi_and_ddg(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "tavily_api_key", "tvly-test")
    monkeypatch.setattr(s, "serpapi_key", "serpapi-test")

    mgr = SearchEngineManager()
    assert [e.name for e in mgr.engines] == ["tavily", "serpapi_google", "duckduckgo"]

    licensed = LicensedSearch()
    assert [e.name for e in licensed.engines] == ["tavily", "serpapi_google"]


@pytest.mark.asyncio
async def test_agent_fetcher_prefers_tavily_and_falls_back_to_serpapi(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-key")
    monkeypatch.setenv("SERPAPI_KEY", "serpapi-key")

    fetcher = HttpxWebFetcher()
    calls: list[str] = []

    async def _fail_tavily(query, *, api_key, cap):
        calls.append("tavily")
        raise RuntimeError("rate limited")

    async def _ok_serpapi(query, *, api_key, cap):
        calls.append("serpapi")
        return ["https://specialeinvest.com", "https://pi-ventures.in"]

    monkeypatch.setattr(fetcher, "_search_tavily", _fail_tavily)
    monkeypatch.setattr(fetcher, "_search_serpapi", _ok_serpapi)

    urls = await fetcher.search_urls("deeptech vc india", max_results=5)
    assert calls == ["tavily", "serpapi"]
    assert urls == ["https://specialeinvest.com", "https://pi-ventures.in"]
