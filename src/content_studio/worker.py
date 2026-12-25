"""The studio's queue, run by the platform's worker.

The queue is the studio's own ``jobs`` table: claiming a row is one atomic statement, so the
quick steps the API runs (fastlane.py) and the passes here never take the same job. The
platform's scheduler starts both passes every minute.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager

import psycopg

from . import jobs, settings
from .db import DSN

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 60
#: One render at a time on this server; an arbitrary number that names the lock.
MEDIA_LOCK = 7_240_051
#: A pass takes no new job after this long, well before the worker's time limit.
MEDIA_SECONDS = 1800


def tick(limit: int = 20) -> dict:
    """The light work: due posts, follow-ups, news, clean-up."""
    return jobs.tick(limit, exclude_kinds=jobs.HEAVY_KINDS)


@contextmanager
def _reporting_in():
    """Say every minute that this worker is alive, also while a long render runs."""
    done = threading.Event()
    capabilities = settings.worker_capabilities()

    def beat() -> None:
        while True:
            try:
                settings.beat(jobs.WORKER_ID, "media", capabilities)
            except Exception:  # noqa: BLE001 - a missed beat is logged, never fatal
                log.warning("studio worker: heartbeat failed", exc_info=True)
            if done.wait(HEARTBEAT_SECONDS):
                return

    thread = threading.Thread(target=beat, name="studio-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(5)


def media(seconds: float = MEDIA_SECONDS) -> dict | None:
    """Renders and conversions, until none is left. ``None`` when another pass is at it."""
    with psycopg.connect(DSN, autocommit=True) as lock:
        # Released by the database if this process dies.
        if not lock.execute("SELECT pg_try_advisory_lock(%s)", (MEDIA_LOCK,)).fetchone()[0]:
            return None
        jobs.IS_WORKER = True
        jobs.register_handlers()
        settings.refresh(force=True)
        started, ran = time.monotonic(), 0
        with _reporting_in():
            while time.monotonic() - started < seconds:
                claimed = jobs.claim(1, kinds=jobs.HEAVY_KINDS)
                if not claimed:
                    break
                jobs.run_one(claimed[0])
                ran += 1
        return {"ran": ran}
