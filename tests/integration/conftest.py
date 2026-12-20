"""Shared fixtures for integration tests.

These run against a real PostgreSQL database. Set ``DATABASE_URL`` before
running them, for example::

    $env:DATABASE_URL = "postgresql://aerora@127.0.0.1:5499/deeptech_outreach"
    python -m pytest tests/integration

Without a reachable database every test in this directory is skipped rather
than failing. A skip says "not verified"; a failure says "broken", and
confusing the two makes the suite useless as a signal.
"""

import os

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

DATABASE_URL = os.environ.get("DATABASE_URL", "")


def _async_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://").replace(
        "postgresql+psycopg2://", "postgresql+asyncpg://"
    )


def _sync_url(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://").replace(
        "postgresql://", "postgresql+psycopg2://"
    )


def _reachable(url: str) -> bool:
    """Whether a synchronous connection can be opened."""
    if not url:
        return False
    try:
        from sqlalchemy import create_engine, text

        sync = create_engine(_sync_url(url), connect_args={"connect_timeout": 3})
        with sync.connect() as conn:
            conn.execute(text("SELECT 1"))
        sync.dispose()
        return True
    except Exception:
        return False


DB_AVAILABLE = _reachable(DATABASE_URL)

requires_db = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason="No reachable PostgreSQL. Set DATABASE_URL to run integration tests.",
)


@pytest.fixture(scope="session", autouse=True)
def _schema():
    """Create the schema once, before any integration test runs.

    These tests previously assumed the database already had its tables, which
    held only when someone had run the migrations by hand first. A continuous
    integration service starts an empty PostgreSQL every time, so every test
    here failed on ``relation "fundraising_rounds" does not exist`` -- and
    because the lint step failed earlier in the job, nobody ever saw it.

    ``create_all`` rather than the Alembic chain: these tests assert what the
    models declare (NUMERIC precision, real enum types, the send-once unique
    constraint), and it is also what the application itself does at startup.
    ``checkfirst`` is on by default, so pointing DATABASE_URL at an
    already-migrated database creates nothing and destroys nothing.
    """
    if not DB_AVAILABLE:
        return

    from sqlalchemy import create_engine

    import src.database.models  # noqa: F401 - imports register every table
    from src.database.connection import Base

    engine = create_engine(_sync_url(DATABASE_URL))
    try:
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()


@pytest.fixture
async def engine():
    engine = create_async_engine(_async_url(DATABASE_URL), poolclass=None)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine):
    """A session wrapped in a transaction that is always rolled back.

    Integration tests share one database, so each must leave it exactly as it
    found it. Rolling back rather than deleting means a failing test cannot
    strand rows for the next one.
    """
    async with engine.connect() as connection:
        transaction = await connection.begin()
        maker = async_sessionmaker(bind=connection, expire_on_commit=False)
        async with maker() as s:
            yield s
        await transaction.rollback()
