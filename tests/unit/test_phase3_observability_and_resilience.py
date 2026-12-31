"""Phase 3 TDD suite: Observability (/livez, /readyz, /metrics), Resilience & CI gates."""

from __future__ import annotations

import pathlib
from unittest.mock import AsyncMock

import aiohttp
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.agent_service.main import create_agent_app
from apps.agent_service.providers.gemini_provider import GeminiProvider
from src.platform.clients.agent_client import CircuitBreaker
from src.platform.core.module import create_default_platform_module


# ---------------------------------------------------------------------------
# Task 1: Observability (/livez, /readyz, Prometheus /metrics, structlog)
# ---------------------------------------------------------------------------


def test_prometheus_metrics_middleware_tracks_red_and_exposes_metrics() -> None:
    from src.platform.observability.metrics import install_observability

    app = FastAPI()
    install_observability(app)

    @app.get("/items/{item_id}")
    async def read_item(item_id: int):
        return {"id": item_id}

    client = TestClient(app)
    r = client.get("/items/42")
    assert r.status_code == 200

    # Local TestClient ("testclient" / loopback) or valid X-Service-Token can scrape /metrics
    m = client.get("/metrics")
    assert m.status_code == 200
    body = m.text
    assert "aerora_http_requests_total" in body
    assert "aerora_http_request_duration_seconds" in body
    # Cardinality guard: route template "/items/{item_id}" recorded, NOT raw "/items/42"
    assert "/items/{item_id}" in body
    assert "/items/42" not in body


def test_agent_service_exposes_livez_and_readyz_without_service_token() -> None:
    app = create_agent_app(service_token="top-secret")
    client = TestClient(app)
    assert client.get("/livez").status_code == 200
    assert client.get("/readyz").status_code == 200


def test_core_app_exposes_livez_and_readyz_routes() -> None:
    from src.core.middleware import is_public
    from src.dashboard.backend.main import app

    paths = set(app.openapi()["paths"].keys())
    assert "/livez" in paths
    assert "/readyz" in paths
    assert is_public("/livez") is True
    assert is_public("/readyz") is True


# ---------------------------------------------------------------------------
# Task 2: Resilience — Single-Probe Half-Open CircuitBreaker, Jitter, 4xx, SerpAPI
# ---------------------------------------------------------------------------


def test_circuit_breaker_admits_single_half_open_probe_not_thundering_herd() -> None:
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout_s=10.0)
    assert breaker.allow_request() is True
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.is_open is True
    assert breaker.allow_request() is False

    # Force recovery window expiry
    breaker._opened_at = (breaker._opened_at or 0.0) - 20.0
    # First caller gets the single half-open probe slot
    assert breaker.allow_request() is True
    # Concurrent second caller is rejected while probe is in flight (no thundering herd!)
    assert breaker.allow_request() is False

    # Success closes the circuit cleanly
    breaker.record_success()
    assert breaker.is_open is False
    assert breaker.allow_request() is True


@pytest.mark.asyncio
async def test_llm_provider_respects_retry_after_header_on_429(monkeypatch) -> None:
    sleeps: list[float] = []

    async def _fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr("asyncio.sleep", _fake_sleep)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, text="rate limited")
        return httpx.Response(200, json={"output_text": "ok", "usage": {"total_tokens": 5}})

    provider = GeminiProvider(
        api_key="test-key",
        max_retries=2,
        transport=httpx.MockTransport(handler),
    )
    res = await provider.complete(system_prompt="s", user_prompt="u")
    assert res.text == "ok"
    assert len(sleeps) == 1
    assert sleeps[0] >= 2.0


def test_rate_limiter_uses_time_monotonic_outside_running_event_loop() -> None:
    from src.utils.http import RateLimiter, _is_retryable_http_error

    # Must construct cleanly with NO running asyncio event loop
    limiter = RateLimiter(rate=5.0, burst=5)
    assert limiter.last_update > 0

    # 404 ClientResponseError is NOT retryable; 503 and 429 ARE retryable
    req_info = aiohttp.RequestInfo(
        url=aiohttp.client.URL("https://example.com"),
        method="GET",
        headers={},
        real_url=aiohttp.client.URL("https://example.com"),
    )
    err_404 = aiohttp.ClientResponseError(req_info, (), status=404)
    err_503 = aiohttp.ClientResponseError(req_info, (), status=503)
    err_429 = aiohttp.ClientResponseError(req_info, (), status=429)
    assert _is_retryable_http_error(err_404) is False
    assert _is_retryable_http_error(err_503) is True
    assert _is_retryable_http_error(err_429) is True


@pytest.mark.asyncio
async def test_serpapi_reraises_error_so_licensed_search_fails_over(monkeypatch) -> None:
    from src.search_engines.serpapi import SerpAPISearchEngine

    engine = SerpAPISearchEngine(api_key="test-serp-key")

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("SerpAPI quota exceeded")

    monkeypatch.setattr("src.utils.http.AsyncHTTPClient.get_json", _boom)
    with pytest.raises(RuntimeError, match="SerpAPI quota exceeded"):
        await engine.search("deeptech vc india")


# ---------------------------------------------------------------------------
# Task 3: Dead CacheManager removed & CI quality/boundary gates enabled
# ---------------------------------------------------------------------------


def test_dead_unbounded_cache_manager_removed_and_ci_gates_active() -> None:
    import src.utils as utils_pkg

    assert not hasattr(utils_pkg, "CacheManager")
    assert not pathlib.Path("src/utils/cache.py").exists()

    ci_text = pathlib.Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "test_architecture_boundaries.py" in ci_text
    assert "bandit -q -r src apps packages" in ci_text
