"""Global FastAPI exception mapping and request correlation middleware."""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from src.platform.errors import DomainError


def install_platform_middleware(app: FastAPI) -> None:
    """Attach global DomainError -> JSON handler and X-Request-Id propagation."""

    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body: dict[str, object] = {
            "error": exc.error_code,
            "detail": exc.message,
        }
        if exc.details is not None:
            body["violations"] = exc.details
        if request_id:
            body["request_id"] = request_id
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(StaleDataError)
    async def handle_stale_data(request: Request, _exc: StaleDataError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"error": "stale_version", "detail": "Record was modified concurrently; refresh and retry."},
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity(request: Request, _exc: IntegrityError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"error": "conflict", "detail": "Operation violates a uniqueness or reference constraint."},
        )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers.setdefault("X-Request-Id", request_id)
        return response
