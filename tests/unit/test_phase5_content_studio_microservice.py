"""Phase 5 TDD suite: Content Studio standalone microservice extraction & service auth bridge."""

from __future__ import annotations

import pathlib

import httpx
import pytest
import yaml
from fastapi import FastAPI

from src.platform.middleware.error_handler import install_platform_middleware
from src.platform.modules.internal.router import router as internal_router


# ---------------------------------------------------------------------------
# Task 1: Core API /internal/v1/sessions/{session_id}/studio-role (fail-closed)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_internal_studio_role_endpoint_fails_closed_and_returns_inactive_without_db(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "studio-bridge-secret")
    app = FastAPI()
    install_platform_middleware(app)
    app.include_router(internal_router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://core-api"
    ) as client:
        # Missing token -> 401
        r_no_tok = await client.get("/internal/v1/sessions/42/studio-role")
        assert r_no_tok.status_code == 401

        # Wrong token -> 401
        r_bad = await client.get(
            "/internal/v1/sessions/42/studio-role",
            headers={"X-Service-Token": "wrong"},
        )
        assert r_bad.status_code == 401

        # Valid token without session_maker -> safe inactive response
        r_ok = await client.get(
            "/internal/v1/sessions/42/studio-role",
            headers={"X-Service-Token": "studio-bridge-secret"},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["active"] is False
        assert body["role"] is None


# ---------------------------------------------------------------------------
# Task 2: Standalone apps/content_studio microservice + /livez + /internal/studio/sessions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_standalone_content_studio_app_livez_security_headers_and_session_endpoint(monkeypatch) -> None:
    from apps.content_studio.main import create_content_studio_app

    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "studio-bridge-secret")
    studio_app = create_content_studio_app(enable_lifespan=False)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=studio_app), base_url="http://content-studio"
    ) as client:
        livez = await client.get("/livez")
        assert livez.status_code == 200
        assert livez.json()["status"] == "alive"
        assert livez.json()["service"] == "content-studio"
        assert livez.headers.get("X-Content-Type-Options") == "nosniff"
        assert livez.headers.get("X-Frame-Options") == "DENY"

        # Fail closed without service token
        unauth = await client.post(
            "/internal/studio/sessions",
            json={
                "email": "founder@aerora.in",
                "name": "Founder",
                "role": "owner",
                "platform_user_id": 1,
                "platform_session_id": 10,
            },
        )
        assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_content_studio_session_bridge_validates_role_via_core_http(monkeypatch) -> None:
    from apps.content_studio.session_bridge import HttpCoreSessionVerifier

    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "studio-bridge-secret")

    # Fake Core API returning active owner for session 7 and inactive for session 99
    fake_core = FastAPI()

    @fake_core.get("/internal/v1/sessions/{session_id}/studio-role")
    async def _role(session_id: int):
        if session_id == 7:
            return {"active": True, "role": "owner"}
        return {"active": False, "role": None}

    verifier = HttpCoreSessionVerifier(
        core_api_url="http://core-api",
        service_token="studio-bridge-secret",
        transport=httpx.ASGITransport(app=fake_core),
    )
    assert await verifier.resolve_role(7) == "owner"
    assert await verifier.resolve_role(99) is None


# ---------------------------------------------------------------------------
# Task 3: Core Platform HttpContentStudioClient for external mode
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_http_content_studio_client_opens_session_and_checks_health() -> None:
    from src.platform.clients.content_studio_client import HttpContentStudioClient

    fake_studio = FastAPI()

    @fake_studio.get("/livez")
    async def _livez():
        return {"status": "alive", "service": "content-studio"}

    @fake_studio.post("/internal/studio/sessions")
    async def _open(payload: dict):
        assert payload["email"] == "founder@aerora.in"
        assert payload["role"] == "owner"
        return {"token": "tok-studio-123"}

    client = HttpContentStudioClient(
        base_url="http://content-studio:8200",
        service_token="studio-bridge-secret",
        transport=httpx.ASGITransport(app=fake_studio),
    )
    assert await client.is_healthy() is True
    tok = await client.open_session(
        email="founder@aerora.in",
        name="Founder",
        role="owner",
        platform_user_id=1,
        platform_session_id=7,
        client_ip="127.0.0.1",
        user_agent="pytest",
    )
    assert tok == "tok-studio-123"


# ---------------------------------------------------------------------------
# Task 4: Prod Compose, Caddyfile routing, Dedicated Dockerfile & CI smoke
# ---------------------------------------------------------------------------


def test_prod_compose_caddy_and_dockerfile_wire_standalone_content_studio() -> None:
    compose = yaml.safe_load(
        pathlib.Path("docker/docker-compose.prod.yml").read_text(encoding="utf-8")
    )
    services = compose["services"]
    assert "content-studio" in services, "docker-compose.prod.yml must define content-studio service"
    cs = services["content-studio"]
    assert "healthcheck" in cs, "content-studio must define its own healthcheck"
    assert "edge" in cs.get("networks", []), "content-studio must sit on edge network for Caddy"
    assert any("apps.content_studio.main:app" in str(c) for c in (cs["command"] if isinstance(cs["command"], list) else [cs["command"]]))

    api_env = services["api"]["environment"]
    assert any(e.startswith("CONTENT_STUDIO_MODE=external") or "CONTENT_STUDIO_MODE:-external" in e for e in api_env)
    assert any("CONTENT_STUDIO_URL=" in e for e in api_env)

    caddy = pathlib.Path("docker/Caddyfile").read_text(encoding="utf-8")
    assert "content-studio:8200" in caddy
    for route_prefix in ("/admin", "/approvals", "/obs/v1", "/industry-news", "/media/grant"):
        assert route_prefix in caddy, f"Caddyfile missing Content Studio route prefix: {route_prefix}"

    cs_dockerfile = pathlib.Path("apps/content_studio/Dockerfile")
    assert cs_dockerfile.is_file(), "Missing dedicated apps/content_studio/Dockerfile"
    assert "apps.content_studio.main:app" in cs_dockerfile.read_text(encoding="utf-8")

    ci_text = pathlib.Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "apps.content_studio.main" in ci_text
