"""Standalone FastAPI entrypoint for the decoupled AI Agent Service."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from apps.agent_service.api.outreach_router import router as outreach_router
from apps.agent_service.fx.container import AgentServiceContainer, build_agent_container
from apps.agent_service.middleware.service_auth import install_agent_middleware
from apps.agent_service.providers.base import ProviderAuthError, ProviderFailure, ProviderRateLimitError


def create_agent_app(
    container: AgentServiceContainer | None = None,
    service_token: str | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Aerora Agent Service",
        version="1.0.0",
        description="Decoupled AI Agent & Character Runtime (zero DB ORM coupling)",
    )
    app.state.container = container or build_agent_container()
    install_agent_middleware(app, service_token=service_token)
    app.include_router(outreach_router)

    @app.exception_handler(ProviderFailure)
    async def _provider_error_handler(_request: Request, exc: ProviderFailure) -> JSONResponse:
        if isinstance(exc, ProviderAuthError):
            return JSONResponse(
                status_code=400,
                content={
                    "error": "llm_auth_failed",
                    "detail": f"{exc}. Please check your {exc.provider.upper()} API key in Settings.",
                },
            )
        if isinstance(exc, ProviderRateLimitError):
            return JSONResponse(
                status_code=429,
                content={
                    "error": "llm_rate_limited",
                    "detail": f"{exc}. Rate limit reached on {exc.provider.upper()} — try again shortly or switch LLM provider in Settings.",
                },
            )
        return JSONResponse(
            status_code=502,
            content={"error": "llm_provider_error", "detail": str(exc)},
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        llm = app.state.container.llm
        return {
            "status": "ok",
            "service": "agent-service",
            "provider": getattr(llm, "provider_name", "custom"),
            "model": llm.model_name,
        }

    @app.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "alive", "service": "agent-service"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        llm = app.state.container.llm
        return {
            "status": "ready",
            "service": "agent-service",
            "provider": getattr(llm, "provider_name", "custom"),
            "model": llm.model_name,
        }

    return app


app = create_agent_app()
