"""Standalone Content Studio ASGI microservice (port 8200).

Run directly with:
    uvicorn apps.content_studio.main:app --host 0.0.0.0 --port 8200 --no-server-header

Mounts 100% of ``src.content_studio`` routes (video studio, industry news, carousels,
social publishing, approvals, OBS device endpoints ``/obs/v1/*``) inside an isolated
process/container with its own health probes and fail-closed HTTP session bridge to Core API.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import os
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apps.content_studio.session_bridge import (
    HttpCoreSessionVerifier,
    StandaloneStudioGuardMiddleware,
    issue_studio_session,
)


class OpenStudioSessionRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    name: str = Field(min_length=1, max_length=320)
    role: str = Field(pattern="^(viewer|editor|manager|admin|owner)$")
    platform_user_id: int | None = None
    platform_session_id: int | None = None
    client_ip: str = ""
    user_agent: str = ""


class OpenStudioSessionResponse(BaseModel):
    token: str


def _verify_service_token(request: Request) -> None:
    expected = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
    provided = (request.headers.get("X-Service-Token") or "").strip()
    if not expected or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Valid X-Service-Token required.")


def create_content_studio_app(
    *,
    enable_lifespan: bool = True,
    core_api_url: str | None = None,
    verifier: HttpCoreSessionVerifier | None = None,
) -> FastAPI:
    from src.content_studio import app as studio_module

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        if enable_lifespan:
            await run_in_threadpool(studio_module.start)
        try:
            yield
        finally:
            if enable_lifespan:
                studio_module.stop()

    service = FastAPI(
        title="Aerora Content Studio Service",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan,
    )

    # Copy middleware & routes from src.content_studio.app without mutating it.
    service.middleware("http")(studio_module._apply_ui_settings)
    for route in studio_module.app.routes:
        if getattr(route, "path", None) in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"):
            continue
        service.router.routes.append(route)

    @service.get("/livez")
    @service.get("/health")
    async def livez() -> dict[str, str]:
        return {"status": "alive", "service": "content-studio"}

    @service.get("/readyz")
    async def readyz() -> JSONResponse:
        from src.content_studio.db import one

        try:
            row = await run_in_threadpool(one, "SELECT 1 AS ok")
            if row and row.get("ok") == 1:
                return JSONResponse({"status": "ready", "service": "content-studio"})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "service": "content-studio", "error": str(exc)},
            )
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "service": "content-studio"},
        )

    @service.post(
        "/internal/studio/sessions",
        response_model=OpenStudioSessionResponse,
        dependencies=[Depends(_verify_service_token)],
    )
    async def open_studio_session(payload: OpenStudioSessionRequest) -> OpenStudioSessionResponse:
        token = await run_in_threadpool(
            issue_studio_session,
            email=payload.email,
            name=payload.name,
            role=payload.role,
            platform_user_id=payload.platform_user_id,
            platform_session_id=payload.platform_session_id,
            client_ip=payload.client_ip,
            user_agent=payload.user_agent,
        )
        return OpenStudioSessionResponse(token=token)

    resolved_verifier = verifier or HttpCoreSessionVerifier(core_api_url=core_api_url)
    service.add_middleware(StandaloneStudioGuardMiddleware, verifier=resolved_verifier)
    return service


app = create_content_studio_app()
