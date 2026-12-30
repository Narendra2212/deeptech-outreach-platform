"""Prometheus RED & resilience metrics with strict low-cardinality labels.

Cardinality guard: labels always use the FastAPI route template (e.g. ``/api/v2/campaigns/{campaign_id}``)
and status class (``2xx``, ``4xx``, ``5xx``) — NEVER raw URL paths containing entity IDs.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import time

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS_TOTAL = Counter(
    "aerora_http_requests_total",
    "Total HTTP requests handled by Aerora Core API",
    labelnames=("method", "route", "status_class"),
)

HTTP_REQUEST_DURATION = Histogram(
    "aerora_http_request_duration_seconds",
    "HTTP request duration in seconds",
    labelnames=("method", "route"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0),
)

CIRCUIT_BREAKER_STATE = Gauge(
    "aerora_circuit_breaker_state",
    "Circuit breaker state per dependency (0=closed, 1=open, 2=half_open)",
    labelnames=("dependency",),
)

DISPATCH_RESULTS_TOTAL = Counter(
    "aerora_campaign_dispatch_results_total",
    "Email campaign dispatch outcomes by status",
    labelnames=("provider", "status"),
)


def _route_label(request: Request) -> str:
    route = request.scope.get("route")
    path_tpl = getattr(route, "path", None)
    if isinstance(path_tpl, str) and path_tpl:
        return path_tpl
    return "__unmatched__"


def _status_class(code: int) -> str:
    return f"{code // 100}xx"


def _can_scrape_metrics(request: Request) -> bool:
    expected = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
    provided = (request.headers.get("X-Service-Token") or "").strip()
    if expected and provided and hmac.compare_digest(provided, expected):
        return True
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def install_observability(app: FastAPI) -> None:
    """Attach RED metrics middleware and private /metrics scrape endpoint."""
    if getattr(app.state, "_observability_installed", False):
        return
    app.state._observability_installed = True

    @app.middleware("http")
    async def record_red_metrics(request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - started
            route = _route_label(request)
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                route=route,
                status_class=_status_class(status_code),
            ).inc()
            HTTP_REQUEST_DURATION.labels(method=request.method, route=route).observe(elapsed)

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics(request: Request) -> Response:
        if not _can_scrape_metrics(request):
            return JSONResponse(status_code=403, content={"detail": "Metrics restricted to internal scrapers"})
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
