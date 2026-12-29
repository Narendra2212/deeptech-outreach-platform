"""Verify the migration chain against a real, disposable PostgreSQL server.

Creates and drops its own scratch databases, so it needs a role with CREATEDB
and never touches the database named in the URL.

Checks that:

1. an empty database upgrades to head, and the result matches the models;
2. a database built by the old ``create_all`` startup is adopted and upgraded
   with its rows intact;
3. several processes starting at once do not collide;
4. the chain downgrades to nothing and comes back;
5. money is never stored in a floating-point column.

Usage:
    VERIFY_DATABASE_URL=postgresql://... python scripts/verify_migrations.py
"""

import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, make_url, text

from src.database import Base
from src.database.migrate import _config, sync_url, upgrade_database

#: Tables that existed at 20261220_04, the last release that used create_all.
NEW_SINCE = {
    "users", "user_roles", "user_sessions", "audit_events", "approval_policies",
    "approval_requests", "approval_decisions", "work_items", "notifications", "erp_links",
    "compliance_obligations", "compliance_filings", "compliance_evidence",
    "prototype_projects", "project_milestones", "milestone_dependencies", "milestone_proofs",
    "spending_budgets", "spending_budget_lines", "purchases", "purchase_lines", "recurring_costs",
    "spending_bills", "spending_bill_files", "spending_payments", "cash_balances",
    "company_documents", "company_document_versions", "company_document_readers",
    "prepared_papers", "workflow_rules", "workflow_runs", "bank_accounts", "bank_imports", "bank_rules", "bank_lines", "tax_profile", "tax_rates",
    "tax_deposits", "tax_bill_details", "tax_invoices", "tax_invoice_receipts",
    "tax_portal_entries", "tax_papers",
    "content_plans", "content_runs", "content_outputs", "content_results",
    "campaigns", "campaign_steps", "campaign_recipients", "investor_activities",
    "data_room_files", "data_room_links", "data_room_link_files", "data_room_views",
    "grant_applications", "grant_requirements", "grant_budget_lines", "grant_milestones",
    "grant_expenses", "sales_account_findings", "weekly_reports", "weekly_report_comments",
    "company_facts", "grant_details", "grant_rules", "grant_sources",
    "crm_tags", "crm_fields", "crm_values", "crm_lists", "crm_separate",
    "automation_settings", "automation_runs", "sending_policies", "sales_requirements", "sales_site_assessments", "customer_orders", "company_capabilities", "tenders", "tender_requirements",
    "outbox_events", "campaign_dispatch_jobs",
}  # fmt: skip


@contextmanager
def scratch(admin_url: str):
    name = f"verify_{uuid.uuid4().hex[:12]}"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        yield url, engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def differences(engine) -> list:
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def main() -> int:
    raw = os.environ.get("VERIFY_DATABASE_URL")
    if not raw:
        print("VERIFY_DATABASE_URL is not set", file=sys.stderr)
        return 2
    admin_url = sync_url(raw)

    with scratch(admin_url) as (url, engine):
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(upgrade_database, [url] * 4))
        print("empty database       : upgraded by 4 concurrent processes")

        drift = differences(engine)
        assert not drift, f"models and migrations differ: {drift}"
        print("models vs migrations : identical")

        with engine.connect() as conn:
            floats = conn.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND data_type IN ('double precision', 'real') "
                    # The crawler's externally sourced estimates, not our books.
                    "AND table_name NOT IN ('opportunities', 'investors', 'startups', "
                    "'duplicate_records', 'contacts')"
                )
            ).fetchall()
        money = [f for f in floats if "score" not in f[1]]
        assert not money, f"floating-point columns: {money}"
        print("float money columns  : none")

        with engine.begin() as conn:
            command.downgrade(_config(conn), "base")
        left = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert not left, f"downgrade left {left}"
        with engine.connect() as conn:
            types = conn.execute(text("SELECT typname FROM pg_type WHERE typtype='e'")).fetchall()
        assert not types, f"downgrade left types {types}"
        print("downgrade to base    : clean")
        upgrade_database(url)
        print("re-upgrade           : ok")

    with scratch(admin_url) as (url, engine):
        with engine.begin() as conn:
            command.upgrade(_config(conn), "20261220_04")
            conn.execute(text("DROP TABLE alembic_version"))
            conn.execute(
                text(
                    "INSERT INTO suppressions (scope, value, normalized_value, reason, source, "
                    "active, created_at, updated_at) VALUES "
                    "('EMAIL', 'a@b.c', 'a@b.c', 'asked', 'FOUNDER', true, now(), now())"
                )
            )
        upgrade_database(url)
        assert not differences(engine)
        with engine.connect() as conn:
            kept = conn.execute(text("SELECT count(*) FROM suppressions")).scalar()
        assert kept == 1, "existing rows were lost"
        assert set(inspect(engine).get_table_names()) >= NEW_SINCE
        print("create_all database  : adopted, upgraded, rows kept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
