"""FastAPI application for DeepTech Outreach Dashboard."""

from contextlib import asynccontextmanager
from pathlib import Path as FilePath
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_engine.ranker import OpportunityRanker, StartupProfile
from src.config.secrets import apply_stored_credentials
from src.config.settings import get_settings
from src.content_studio import app as content_studio
from src.content_studio.gateway import Gateway
from src.core.limits import Limits
from src.core.middleware import install as install_guard
from src.crm.manager import CRMManager
from src.dashboard.backend.routers import (
    access as access_router,
    accounts as accounts_router,
    agent_registry as agent_registry_router,
    agents as agents_router,
    automations as automations_router,
    banking as banking_router,
    campaigns as campaigns_router,
    company as company_router,
    compliance as compliance_router,
    core as core_router,
    directory as directory_router,
    documents as documents_router,
    erp as erp_router,
    finance as finance_router,
    funding as funding_router,
    fundraising as fundraising_router,
    grants as grants_router,
    marketing as marketing_router,
    meetings as meetings_router,
    overview as overview_router,
    papers as papers_router,
    projects as projects_router,
    reports as reports_router,
    sales as sales_router,
    settings as settings_router,
    skills as skills_router,
    spending as spending_router,
    tasks as tasks_router,
    tax as tax_router,
    workflows as workflows_router,
)
from src.database.connection import AsyncSessionLocal, engine, get_db
from src.database.migrate import upgrade_database
from src.database.models import Investor, Opportunity
from src.platform.core.module import create_default_platform_module
from src.utils.logging import configure_logging, get_logger

#: Static assets for the operator interface. Served by this process rather than
#: a separate web server: the UI is a handful of files with no build step, and
#: a second deployable would be more to run than it is worth.
FRONTEND_DIR = FilePath(__file__).resolve().parents[1] / "frontend"
REACT_DIST_DIR = FilePath(__file__).resolve().parents[3] / "frontend" / "dist"

logger = get_logger(__name__)
settings = get_settings()
configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.refuse_weak_secrets()
    await run_in_threadpool(upgrade_database)

    # Credentials saved from the interface live encrypted in the database.
    # Load them into the running configuration so the rest of the application
    # sees them the way it sees environment variables. A failure here must not
    # stop the service: the interface is how an operator would fix it.
    async with AsyncSessionLocal() as session:
        try:
            applied = await apply_stored_credentials(session)
            logger.info("Stored credentials loaded", count=len(applied))
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            logger.warning("Could not load stored credentials", error=str(exc))

    try:
        from src.platform.clients.agent_client import sync_agent_credentials_from_env

        await sync_agent_credentials_from_env(app.state.platform_container.agent_client)
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.warning("Could not sync credentials to agent-service on startup", error=str(exc))

    if not settings.is_content_studio_external:
        await run_in_threadpool(content_studio.start)
    else:
        logger.info(
            "Content Studio running in external microservice mode",
            url=settings.content_studio_url or "http://content-studio:8200",
        )

    yield
    if not settings.is_content_studio_external:
        content_studio.stop()
    await engine.dispose()
    logger.info("Application shutdown")


app = FastAPI(
    title="DeepTech Outreach Platform",
    description="API for DeepTech Startup Outreach Platform",
    version="1.0.0",
    lifespan=lifespan,
)

if settings.is_development:
    # The interface is served from the same address, so no other site needs access.
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )

app.include_router(skills_router.router)
app.include_router(finance_router.router)
app.include_router(agents_router.router)
app.include_router(agent_registry_router.router)
app.include_router(directory_router.router)
app.include_router(fundraising_router.router)
app.include_router(fundraising_router.public_router)
app.include_router(funding_router.router)
app.include_router(grants_router.router)
app.include_router(company_router.router)
app.include_router(campaigns_router.router)
app.include_router(settings_router.router)
app.include_router(meetings_router.router)
app.include_router(marketing_router.router)
app.include_router(projects_router.router)
app.include_router(spending_router.router)
app.include_router(banking_router.router)
app.include_router(tax_router.router)
app.include_router(workflows_router.router)
app.include_router(papers_router.router)
app.include_router(documents_router.router)
app.include_router(automations_router.router)
app.include_router(accounts_router.router)
app.include_router(access_router.router)
app.include_router(tasks_router.router)
app.include_router(core_router.router)
app.include_router(sales_router.router)
app.include_router(erp_router.router)
app.include_router(overview_router.router)
app.include_router(compliance_router.router)
app.include_router(reports_router.router)
app.include_router(sales_router.public_router)

# Postiz-style declarative PlatformModule (registers routers, managers, DI container & middleware)
create_default_platform_module().register(app)

# Everything except the interface's own files and /health needs a signed-in
# caller with the right permission; see src/core/middleware.py.
install_guard(app, settings, AsyncSessionLocal)
# Outside it: in embedded dev/test mode, Gateway mounts Content Studio in-process.
# In external microservice mode (prod), Caddy routes Studio paths directly to content-studio:8200.
if not settings.is_content_studio_external:
    app.add_middleware(Gateway, studio=content_studio.app, platform=app, settings=settings)
# Outermost of all, so that a flood costs nothing behind it.
app.add_middleware(Limits, settings=settings)


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    """Send browsers to the configured primary interface (/app/ in prod, /ui/ in legacy/test mode)."""
    target = "/app/" if get_settings().primary_ui_path.rstrip("/") == "/app" else "/ui/"
    return RedirectResponse(url=target, status_code=307)


if FRONTEND_DIR.is_dir():
    # ``html=True`` serves index.html for /ui/ and for unknown subpaths, which
    # is what the hash-routed single page needs.
    app.mount("/ui", StaticFiles(directory=FRONTEND_DIR, html=True), name="ui")
else:  # pragma: no cover - only if the package was built without the frontend
    logger.warning("Frontend assets not found; /ui is unavailable", path=str(FRONTEND_DIR))


if REACT_DIST_DIR.is_dir() and (REACT_DIST_DIR / "index.html").is_file():
    react_assets_dir = REACT_DIST_DIR / "assets"
    if react_assets_dir.is_dir():
        app.mount("/app/assets", StaticFiles(directory=react_assets_dir), name="react_assets")

    @app.get("/app", include_in_schema=False)
    async def react_app_redirect() -> RedirectResponse:
        return RedirectResponse(url="/app/", status_code=307)

    @app.get("/app/{full_path:path}", include_in_schema=False)
    async def react_app_spa(full_path: str):
        candidate = (REACT_DIST_DIR / full_path).resolve()
        if (
            full_path
            and candidate.is_file()
            and REACT_DIST_DIR.resolve() in candidate.parents
        ):
            return FileResponse(candidate)
        return FileResponse(REACT_DIST_DIR / "index.html")


async def get_db_session() -> AsyncSession:
    async for session in get_db():
        yield session


@app.get("/api/opportunities")
async def list_opportunities(
    sector: str | None = Query(None),
    country: str | None = Query(None),
    opportunity_type: str | None = Query(None),
    min_score: float | None = Query(None, ge=0, le=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db_session),
):
    """List opportunities with filters."""
    from sqlalchemy import select

    query = select(Opportunity).where(Opportunity.is_active)
    if sector:
        query = query.where(Opportunity.sectors.contains([sector]))
    if country:
        query = query.where(Opportunity.country == country.lower())
    if opportunity_type:
        query = query.where(Opportunity.opportunity_type == opportunity_type)
    if min_score:
        query = query.where(Opportunity.opportunity_score >= min_score)
    query = query.order_by(Opportunity.opportunity_score.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    opportunities = result.scalars().all()
    return {
        "items": [
            {
                "id": o.id,
                "name": o.name,
                "type": o.opportunity_type,
                "sectors": o.sectors,
                "country": o.country,
                "funding": o.funding_amount,
                "score": o.opportunity_score,
                "deadline": o.application_closes.isoformat() if o.application_closes else None,
                "website": o.website,
            }
            for o in opportunities
        ],
        "total": len(opportunities),
        "offset": offset,
        "limit": limit,
    }


@app.get("/api/opportunities/{opportunity_id}")
async def get_opportunity(opportunity_id: int, db: AsyncSession = Depends(get_db_session)):
    """Get opportunity details."""
    from sqlalchemy import select

    result = await db.execute(select(Opportunity).where(Opportunity.id == opportunity_id))
    opp = result.scalar_one_or_none()
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {
        "id": opp.id,
        "name": opp.name,
        "type": opp.opportunity_type,
        "sectors": opp.sectors,
        "country": opp.country,
        "city": opp.city,
        "description": opp.description,
        "eligibility": opp.eligibility,
        "funding": opp.funding_amount,
        "equity": opp.equity_percentage,
        "deadline": opp.application_closes.isoformat() if opp.application_closes else None,
        "is_rolling": opp.is_rolling,
        "website": opp.website,
        "application_url": opp.application_url,
        "email": opp.email,
        "linkedin": opp.linkedin_url,
        "score": opp.opportunity_score,
        "priority": opp.priority,
        "contacts": [
            {"name": c.name, "role": c.role, "email": c.email, "email_status": c.email_status}
            for c in opp.contacts
        ],
    }


@app.post("/api/opportunities/{opportunity_id}/rank")
async def rank_opportunity(
    opportunity_id: int, startup_profile: dict, db: AsyncSession = Depends(get_db_session)
):
    """Rank a specific opportunity against startup profile."""
    from sqlalchemy import select

    result = await db.execute(select(Opportunity).where(Opportunity.id == opportunity_id))
    opp = result.scalar_one_or_none()
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    ranker = OpportunityRanker()
    profile = StartupProfile(**startup_profile)
    scored = ranker.rank_opportunities(
        [
            {
                "id": opp.id,
                "name": opp.name,
                "opportunity_type": opp.opportunity_type,
                "sectors": opp.sectors,
                "country": opp.country,
                "description": opp.description,
                "funding_amount": opp.funding_amount,
                "funding_max": opp.funding_max,
                "application_closes": opp.application_closes,
                "is_rolling": opp.is_rolling,
                "investment_stage": opp.investment_stage,
                "trl_level": opp.trl_level,
            }
        ],
        profile,
    )
    return scored[0] if scored else None


@app.get("/api/investors")
async def list_investors(
    sector: str | None = Query(None),
    country: str | None = Query(None),
    investor_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db_session),
):
    """List investors with filters."""
    from sqlalchemy import select

    query = select(Investor).where(Investor.is_active)
    if sector:
        query = query.where(Investor.sectors.contains([sector]))
    if country:
        query = query.where(Investor.country == country.lower())
    if investor_type:
        query = query.where(Investor.investor_type == investor_type)
    query = query.order_by(Investor.relevance_score.desc()).limit(limit)
    result = await db.execute(query)
    investors = result.scalars().all()
    return {
        "items": [
            {
                "id": i.id,
                "name": i.name,
                "type": i.investor_type,
                "sectors": i.sectors,
                "country": i.country,
                "ticket_min": i.ticket_size_min,
                "ticket_max": i.ticket_size_max,
                "relevance": i.relevance_score,
            }
            for i in investors
        ],
        "total": len(investors),
    }


@app.get("/api/crm/applications")
async def list_applications(
    status: str | None = Query(None),
    priority: str | None = Query(None),
    overdue: bool = Query(False),
    db: AsyncSession = Depends(get_db_session),
):
    """List CRM applications."""
    crm = CRMManager(db)
    from src.config.constants import ApplicationStatus, Priority

    status_enum = ApplicationStatus(status) if status else None
    priority_enum = Priority(priority) if priority else None
    applications = await crm.get_applications(
        status=status_enum, priority=priority_enum, overdue=overdue
    )
    return {
        "items": [
            {
                "id": app.id,
                "opportunity_name": app.opportunity.name,
                "status": app.status,
                "priority": app.priority,
                "applied_at": app.applied_at.isoformat() if app.applied_at else None,
                "reminder_date": app.reminder_date.isoformat() if app.reminder_date else None,
                "follow_up_date": app.follow_up_date.isoformat() if app.follow_up_date else None,
            }
            for app in applications
        ],
        "total": len(applications),
    }


@app.post("/api/crm/applications")
async def create_application(
    opportunity_id: int,
    notes: str | None = None,
    priority: str = "medium",
    db: AsyncSession = Depends(get_db_session),
):
    """Create new application tracking entry."""
    from src.config.constants import Priority

    crm = CRMManager(db)
    priority_enum = Priority(priority)
    application = await crm.create_application(
        opportunity_id=opportunity_id, notes=notes, priority=priority_enum
    )
    return {"id": application.id, "status": "created"}


@app.get("/api/crm/stats")
async def get_crm_stats(db: AsyncSession = Depends(get_db_session)):
    """Get CRM dashboard statistics."""
    crm = CRMManager(db)
    return await crm.get_dashboard_stats()


@app.get("/api/export/{data_type}")
async def export_data(
    data_type: str,
    # Literal rather than Query(enum=[...]): the `enum` argument was removed
    # from FastAPI's Query, so the older spelling raises TypeError at import
    # time on a current release -- which meant the application could not start
    # in a freshly built container at all. A Literal gives the same validation
    # and the same enum in the OpenAPI schema, and is checked statically.
    format: Literal["csv", "excel", "json"] = Query("csv"),
    db: AsyncSession = Depends(get_db_session),
):
    """Export data in various formats."""
    from src.output.exporter import DataExporter

    exporter = DataExporter(db)
    if data_type == "opportunities":
        data = await exporter.export_opportunities()
    elif data_type == "investors":
        data = await exporter.export_investors()
    elif data_type == "startups":
        data = await exporter.export_startups()
    else:
        raise HTTPException(status_code=400, detail="Invalid data type")
    if format == "csv":
        return await exporter.to_csv(data)
    elif format == "excel":
        return await exporter.to_excel(data)
    else:
        return data


@app.get("/health")
async def health_check():
    """Backwards-compatible liveness endpoint."""
    return {"status": "healthy", "version": "1.0.0"}


@app.get("/livez")
async def liveness_probe():
    """Dependency-free process liveness probe."""
    return {"status": "alive", "version": "1.0.0"}


@app.get("/readyz")
async def readiness_probe():
    """Readiness probe verifying PostgreSQL connectivity within a strict 2s budget."""
    import asyncio

    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    try:
        async with asyncio.timeout(2.0):
            async with AsyncSessionLocal() as session:
                await session.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok", "version": "1.0.0"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Readiness check failed", error=str(exc))
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.dashboard.backend.main:app",
        host=settings.api_host,
        port=settings.api_port,
        workers=settings.api_workers,
        reload=settings.is_development,
    )
