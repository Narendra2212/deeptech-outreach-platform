"""Global FastAPI exception mapping and request correlation middleware."""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
import structlog

from src.platform.errors import DomainError


def _is_retryable(status_code: int) -> bool:
    return status_code in {408, 429, 502, 503, 504}


def install_platform_middleware(app: FastAPI) -> None:
    """Attach canonical DomainError -> JSON handler, X-Request-Id, and structlog context."""

    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body: dict[str, object] = {
            "error": exc.error_code,
            "detail": exc.message,
            "retryable": _is_retryable(exc.status_code),
        }
        if exc.details is not None:
            body["violations"] = exc.details
        if request_id:
            body["request_id"] = request_id
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(StaleDataError)
    async def handle_stale_data(request: Request, _exc: StaleDataError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body: dict[str, object] = {
            "error": "stale_version",
            "detail": "Record was modified concurrently; refresh and retry.",
            "retryable": True,
        }
        if request_id:
            body["request_id"] = request_id
        return JSONResponse(status_code=409, content=body)

    @app.exception_handler(IntegrityError)
    async def handle_integrity(request: Request, _exc: IntegrityError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body: dict[str, object] = {
            "error": "conflict",
            "detail": "Operation violates a uniqueness or reference constraint.",
            "retryable": False,
        }
        if request_id:
            body["request_id"] = request_id
        return JSONResponse(status_code=409, content=body)

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
            response.headers.setdefault("X-Request-Id", request_id)
            return response
        finally:
            structlog.contextvars.clear_contextvars()
