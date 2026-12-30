"""Internal service-to-service auth and request-ID middleware for agent-service."""

from __future__ import annotations

import hmac
import os
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import structlog

_PUBLIC_PROBE_PATHS = frozenset({"/health", "/livez", "/readyz"})


def install_agent_middleware(app: FastAPI, service_token: str | None = None) -> None:
    expected = (service_token if service_token is not None else os.getenv("AGENT_SERVICE_TOKEN", "")).strip()

    @app.middleware("http")
    async def request_context_and_auth(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id, service="agent-service")
        try:
            if request.url.path not in _PUBLIC_PROBE_PATHS and expected:
                supplied = request.headers.get("X-Service-Token", "")
                if not hmac.compare_digest(supplied.encode(), expected.encode()):
                    return JSONResponse(
                        status_code=401,
                        content={"error": "unauthorized_service", "detail": "Invalid or missing X-Service-Token"},
                        headers={"X-Request-Id": request_id},
                    )
            response = await call_next(request)
            response.headers["X-Request-Id"] = request_id
            return response
        finally:
            structlog.contextvars.clear_contextvars()
