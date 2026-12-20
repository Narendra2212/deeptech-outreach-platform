"""Verify the Alembic chain against a real PostgreSQL database.

Reproduces the documented production path: the ten pre-existing tables are
created by ``Base.metadata.create_all`` (as the FastAPI lifespan handler does),
then every migration is applied on top. This is what proves the chain actually
runs rather than merely compiling to SQL.

Usage:
    DATABASE_URL=postgresql://... python scripts/verify_migrations.py
"""

import os
import sys

from sqlalchemy import create_engine, inspect, text

from src.database.connection import Base
import src.database.models  # noqa: F401

# Tables that predate Alembic and are still created at application startup.
PRE_EXISTING = (
    "opportunities",
    "contacts",
    "investors",
    "startups",
    "applications",
    "application_history",
    "outreach_templates",
    "sent_outreach",
    "scraping_jobs",
    "duplicate_records",
)

MIGRATED = (
    "financial_periods",
    "financial_evidence",
    "financial_audit_entries",
    "cap_table_stakeholders",
    "safe_instruments",
    "agent_runs",
    "fundraising_rounds",
    "investor_firms",
    "investor_people",
    "research_sources",
    "research_claims",
    "investor_targets",
    "pipeline_events",
    "warm_introductions",
    "outreach_messages",
    "outreach_approvals",
    "suppressions",
    "send_ledger",
    "investor_meetings",
    "diligence_requests",
    "commitments",
    "fundraising_tasks",
    "app_secrets",
)


def main() -> int:
    url = os.environ.get("VERIFY_DATABASE_URL")
    if not url:
        print("VERIFY_DATABASE_URL is not set", file=sys.stderr)
        return 2

    sync_url = url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
    engine = create_engine(sync_url)

    # Step 1: pre-existing tables, exactly as the lifespan handler creates them.
    tables = [Base.metadata.tables[n] for n in PRE_EXISTING]
    Base.metadata.create_all(engine, tables=tables)
    print(f"create_all: {len(tables)} pre-existing tables")

    # Step 2: migrations.
    from alembic import command
    from alembic.config import Config

    cfg = Config("src/alembic.ini")
    cfg.set_main_option("script_location", "alembic")
    cfg.set_main_option("sqlalchemy.url", sync_url)
    command.upgrade(cfg, "head")
    print("alembic upgrade head: applied")

    # Step 3: verify.
    inspector = inspect(engine)
    present = set(inspector.get_table_names())

    missing = [t for t in PRE_EXISTING + MIGRATED if t not in present]
    if missing:
        print(f"MISSING TABLES: {missing}", file=sys.stderr)
        return 1

    with engine.connect() as conn:
        revision = conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar()

        # Confirm money columns really landed as NUMERIC, not float.
        numeric_check = conn.execute(
            text(
                """
                SELECT column_name, data_type, numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_name = 'financial_periods'
                  AND column_name IN ('payroll', 'saas', 'inflow')
                ORDER BY column_name
                """
            )
        ).fetchall()

        float_columns = conn.execute(
            text(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND data_type IN ('double precision', 'real')
                  AND table_name IN (
                    'financial_periods', 'commitments', 'safe_instruments',
                    'fundraising_rounds', 'cap_table_stakeholders'
                  )
                """
            )
        ).fetchall()

        enum_count = conn.execute(
            text("SELECT count(*) FROM pg_type WHERE typtype = 'e'")
        ).scalar()

        index_count = conn.execute(
            text("SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'")
        ).scalar()

    print(f"alembic_version      : {revision}")
    print(f"tables present       : {len(present)}")
    print(f"enum types           : {enum_count}")
    print(f"indexes              : {index_count}")
    print("money columns        :")
    for name, dtype, precision, scale in numeric_check:
        print(f"  {name:10} {dtype}({precision},{scale})")

    if float_columns:
        print(f"FLOAT COLUMNS FOUND: {float_columns}", file=sys.stderr)
        return 1
    print("float money columns  : none")

    # Step 4: downgrade must also work, or the migration is a one-way door.
    command.downgrade(cfg, "base")
    remaining = set(inspect(engine).get_table_names())
    still_there = [t for t in MIGRATED if t in remaining]
    if still_there:
        print(f"DOWNGRADE LEFT TABLES: {still_there}", file=sys.stderr)
        return 1
    print("downgrade to base    : clean")

    command.upgrade(cfg, "head")
    print("re-upgrade           : ok")

    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
