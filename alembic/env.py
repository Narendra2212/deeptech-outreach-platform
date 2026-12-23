"""Alembic environment configuration."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

import src.database  # noqa: F401 - registers every domain's tables
from src.config.settings import get_settings
from src.database.connection import Base
from src.database.migrate import sync_url

config = context.config
if config.config_file_name is not None:
    # Without this flag the application's own loggers fall silent once a
    # migration has run in-process.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    return sync_url(config.get_main_option("sqlalchemy.url") or str(get_settings().database_url))


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # src.database.migrate passes the connection that holds its lock.
    supplied = config.attributes.get("connection")
    if supplied is not None:
        _run(supplied)
        return
    connectable = create_engine(_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _run(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
