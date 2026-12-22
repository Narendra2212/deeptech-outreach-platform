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

    Built by the same migration runner the application uses at startup, so the
    schema under test is the one that ships.
    """
    if DB_AVAILABLE:
        from src.database.migrate import upgrade_database

        upgrade_database(DATABASE_URL)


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


# -- company operations --------------------------------------------------------
#
# These tests commit, sign in and make concurrent requests, so a rolled-back
# transaction will not do. They get a database of their own.

PASSWORD = "correct horse battery"


@pytest.fixture(scope="session")
def company_url():
    if not DB_AVAILABLE:
        pytest.skip("No reachable PostgreSQL. Set DATABASE_URL to run integration tests.")
    import uuid

    from sqlalchemy import create_engine, make_url, text

    from src.database.migrate import upgrade_database

    name = f"company_{uuid.uuid4().hex[:10]}"
    admin = create_engine(_sync_url(DATABASE_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(_sync_url(DATABASE_URL)).set(database=name)
    url = url.render_as_string(hide_password=False)
    upgrade_database(url)
    yield url
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
async def maker(company_url):
    """A session factory on an empty copy of the company schema."""
    from sqlalchemy import text
    from sqlalchemy.pool import NullPool

    from src.database.connection import Base

    engine = create_async_engine(_async_url(company_url), poolclass=NullPool)
    tables = ", ".join(f'"{t}"' for t in Base.metadata.tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def company(maker, monkeypatch):
    """The real application, with one signed-in client per role.

    ``company("finance")`` signs in as that role; ``company("sales", "two")``
    is a second person with the same one.
    """
    import httpx

    from src.core.identity import IdentityService
    from src.dashboard.backend.main import app, settings

    monkeypatch.setattr(settings, "api_key", "shared-test-key")
    original = app.state.session_maker
    app.state.session_maker = maker
    clients = []

    async def build(token=None, **headers):
        if token:
            headers["Authorization"] = f"Bearer {token}"
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers
        )
        clients.append(client)
        return client

    async def sign_in(role, tag="one"):
        email = f"{role}.{tag}@example.com"
        async with maker() as s:
            from sqlalchemy import select

            from src.core.identity import Principal
            from src.core.models import User
            from src.core.permissions import ALL_PERMISSIONS

            if not await s.scalar(select(User.id).where(User.email == email)):
                setup = Principal("test-setup", ALL_PERMISSIONS, verified=True)
                await IdentityService(s).create_user(
                    email=email, full_name=email, password=PASSWORD, roles=[role], by=setup
                )
                await s.commit()
        client = await build()
        reply = await client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        return await build(token=reply.json()["token"])

    sign_in.anonymous = build
    yield sign_in
    app.state.session_maker = original
    for client in clients:
        await client.aclose()
