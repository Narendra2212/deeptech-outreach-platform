"""Bring the database schema up to date at startup.

Replaces ``Base.metadata.create_all``, which raced when several workers started
together and silently ignored any change to a table that already existed.

Every deployment so far built its schema with ``create_all`` and has no
``alembic_version`` table. Such a database is recognised by what it contains,
stamped at the revision it matches, and upgraded from there. Nothing is dropped.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, inspect, text

from src.database.connection import DATABASE_URL
from src.utils.logging import get_logger

logger = get_logger(__name__)

SCRIPTS = Path(__file__).resolve().parents[2] / "alembic"

#: Arbitrary, but fixed: every process contends for the same advisory lock.
_LOCK_ID = 7_214_530_118

#: (a table that revision introduced, the revision), newest first.
_LANDMARKS = (("app_secrets", "20261220_04"), ("opportunities", "20261218_00"))


class SchemaError(RuntimeError):
    """The database is in a state that must not be migrated automatically."""


def sync_url(url: str) -> str:
    """The psycopg2 form of a PostgreSQL URL.

    Explicit because SQLAlchemy 2.1 made psycopg 3 the default for a bare
    ``postgresql://``, and that driver is not a dependency here.
    """
    _, _, rest = url.partition("://")
    return f"postgresql+psycopg2://{rest}"


def _starting_revision(tables: set[str]) -> str | None:
    """Which revision an unversioned database corresponds to."""
    if not tables:
        return None
    for landmark, revision in _LANDMARKS:
        if landmark in tables:
            return revision
    raise SchemaError(
        "The database has tables but none this application recognises. "
        "Refusing to migrate it; check DATABASE_URL."
    )


def _config(connection: Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(SCRIPTS))
    config.attributes["connection"] = connection
    return config


def upgrade_database(url: str = DATABASE_URL) -> None:
    """Upgrade to the newest revision, one process at a time."""
    engine = create_engine(sync_url(url))
    try:
        with engine.begin() as connection:
            # Held until this transaction ends. Later arrivals wait, then find
            # nothing left to do.
            connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _LOCK_ID})
            tables = set(inspect(connection).get_table_names())
            config = _config(connection)
            if "alembic_version" not in tables:
                revision = _starting_revision(tables)
                if revision:
                    logger.info("Adopting an unversioned database", revision=revision)
                    command.stamp(config, revision)
            command.upgrade(config, "head")
    finally:
        engine.dispose()
    logger.info("Database schema is up to date")
