"""The content studio: news, posts, carousels, videos, articles, review, publishing, results.

Brought over from the company's own Growth OS repository with its pages as they were. It runs
inside the platform's process (gateway.py), with its own tables, and the platform's worker runs
its queue (``tick``).
"""

from __future__ import annotations

import logging
import os
import time

from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import (
    autopilot,
    blog,
    creative,
    drafts,
    engageui,
    engines,
    jobs,
    knowledge,
    legal,
    media,
    migrate,
    notify,
    obsdevice,
    pipeline,
    postizui,
    publicapi,
    publishing,
    reviewui,
    settings,
    socialui,
    storyboardui,
    studio,
    videostudio,
    workspaces,
)
from .auth import end_session
from .common import require_viewer
from .industry_news import routes as industry_news_routes

log = logging.getLogger(__name__)

app = FastAPI(title="Aerora content studio", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def _apply_ui_settings(request: Request, call_next):
    """Pick up settings saved in the UI. At most one indexed query per REFRESH_SECONDS."""
    if time.monotonic() - settings._checked_at >= settings.REFRESH_SECONDS:
        try:
            await run_in_threadpool(settings.refresh)
        except Exception:  # noqa: BLE001
            log.exception("settings refresh failed")
    return await call_next(request)


for module in (
    drafts,
    studio,
    notify,
    jobs,
    media,
    publishing,
    # Accounts, destinations and community rules. `publishing` owns the approval queue.
    socialui,
    autopilot,
    pipeline,
    legal,
    blog,
    creative,
    # Apart from `creative`: its agent-facing routes authenticate with a device token.
    obsdevice,
    # Before videostudio: /admin/video/scene/... is not /admin/video/{project_id}/...
    storyboardui,
    engines,
    videostudio,
    publicapi,
    engageui,
    knowledge,
    postizui,
    reviewui,
    workspaces,
    industry_news_routes,
):
    app.include_router(module.router)


@app.get("/admin", dependencies=[Depends(require_viewer)])
@app.get("/admin/", include_in_schema=False, dependencies=[Depends(require_viewer)])
def home() -> RedirectResponse:
    return RedirectResponse("/admin/pipeline", status_code=303)


@app.post("/logout")
def leave(request: Request) -> RedirectResponse:
    """Leave the studio. The person stays signed in to the platform."""
    end_session(request)
    return RedirectResponse("/ui/#/marketing", status_code=303)


def share_settings() -> None:
    """The studio reads the environment; give it what the platform read from its file."""
    from src.config.settings import get_settings

    shared = get_settings()
    for name in ("SECRET_KEY", "PUBLIC_BASE_URL", "OPENAI_API_KEY"):
        if value := getattr(shared, name.lower(), None):
            os.environ.setdefault(name, str(value))


def first_sources() -> None:
    """A workspace that has no news feeds yet starts with the default ones."""
    from .db import q
    from .industry_news.sources import seed_defaults

    for org in q("""SELECT id FROM organisations o WHERE NOT EXISTS
                       (SELECT 1 FROM industry_news_sources s WHERE s.org_id = o.id)"""):
        seed_defaults(org["id"])


def hide_keys() -> None:
    """No log line carries a key, whichever library wrote it.

    On the handlers, because a filter on a logger does not see what its children write.
    """
    from .safe import RedactingFilter

    for name in ("", "uvicorn", "uvicorn.access", "uvicorn.error", "celery", "celery.task"):
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, RedactingFilter) for f in handler.filters):
                handler.addFilter(RedactingFilter())


def prepare() -> None:
    """Tables, stored settings, job handlers and platform connectors, in that order."""
    from . import connectors, social

    hide_keys()
    share_settings()
    migrate.run()
    settings.refresh(force=True)
    first_sources()
    jobs.register_handlers()
    log.info("content studio connectors: %s", connectors.register() or "none")
    log.info("content studio platforms: %s", social.register() or "none")


def start() -> None:
    """Called by the platform when it starts."""
    from . import fastlane

    # Films, carousels and media conversion belong to the worker.
    os.environ.setdefault("JOB_EXCLUDE_KINDS", "heavy")
    prepare()
    fastlane.start()


def stop() -> None:
    from . import db, fastlane

    fastlane.stop()
    db.close_pool()
