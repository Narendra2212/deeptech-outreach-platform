"""Postiz-style Declarative PlatformModule (mirrors apps/backend/src/api/api.module.ts).

Centralizes registration of:
- Feature routers (controllers)
- Shared managers (MailChannelManager, PlatformContainer)
- Cross-cutting error handlers / middlewares
so ``src/dashboard/backend/main.py`` stays a clean 1-line composition mount.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import APIRouter, FastAPI

from src.platform.fx.container import PlatformContainer, build_platform_container
from src.platform.middleware.error_handler import install_platform_middleware
from src.platform.observability.metrics import install_observability


@dataclass
class PlatformModule:
    """Declarative FastAPI module bundling routers, managers, and middleware."""

    name: str
    routers: list[APIRouter] = field(default_factory=list)
    container: PlatformContainer | None = None

    def register(self, app: FastAPI) -> PlatformContainer:
        resolved = self.container or build_platform_container()
        app.state.platform_container = resolved
        install_platform_middleware(app)
        install_observability(app)
        for router in self.routers:
            app.include_router(router)
        return resolved


def create_default_platform_module(
    container: PlatformContainer | None = None,
) -> PlatformModule:
    """Build the default PlatformModule registering all v2 layered feature modules."""
    from src.platform.modules.agents.router import router as agents_v2_router
    from src.platform.modules.campaigns.router import router as campaigns_v2_router
    from src.platform.modules.crm.router import router as crm_v2_router
    from src.platform.modules.discovery.router import router as discovery_v2_router
    from src.platform.modules.fundraising.router import router as fundraising_v2_router
    from src.platform.modules.grants.router import router as grants_v2_router
    from src.platform.modules.internal.router import router as internal_tools_router

    return PlatformModule(
        name="aerora-platform-v2",
        routers=[
            campaigns_v2_router,
            agents_v2_router,
            crm_v2_router,
            fundraising_v2_router,
            grants_v2_router,
            discovery_v2_router,
            internal_tools_router,
        ],
        container=container,
    )
