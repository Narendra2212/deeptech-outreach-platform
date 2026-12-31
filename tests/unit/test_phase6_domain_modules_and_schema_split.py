"""Phase 6 TDD suite: schema decomposition, layered v2 CRM/Fundraising/Grants/Discovery modules."""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.database import Base
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
)
from src.grants.models import GrantApplication, GrantBudgetLine, GrantExpense
from src.platform.core.module import create_default_platform_module
from src.sales.models import SalesAccount, SalesContact


# ---------------------------------------------------------------------------
# Task 1: src/database/models.py decomposed into domain schema modules
# ---------------------------------------------------------------------------


def test_database_models_split_into_domain_schema_modules_with_zero_drift() -> None:
    schema_dir = pathlib.Path("src/database/schema")
    for fname in ("mixins.py", "discovery.py", "finance.py", "platform.py", "fundraising.py"):
        assert (schema_dir / fname).is_file(), f"Missing domain schema module: {fname}"

    facade_lines = len(
        pathlib.Path("src/database/models.py").read_text(encoding="utf-8").splitlines()
    )
    assert facade_lines <= 110, f"src/database/models.py facade should be <=110 LOC, got {facade_lines}"

    # Verify key tables across all 4 domain schema modules remain registered on Base.metadata
    for table_name in (
        "opportunities",
        "financial_periods",
        "app_secrets",
        "agent_runs",
        "fundraising_rounds",
        "investor_firms",
        "send_ledger",
    ):
        assert table_name in Base.metadata.tables, f"Table {table_name} missing from Base.metadata"


# ---------------------------------------------------------------------------
# Task 2 & 3: Layered CRM, Fundraising, Grants & Discovery v2 services
# ---------------------------------------------------------------------------


async def _make_sqlite_db(tables):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        included = {t.name for t in tables}
        for tbl in tables:
            for fk in tbl.foreign_keys:
                parent = fk.column.table.name
                if parent not in included:
                    await conn.execute(text(f'CREATE TABLE IF NOT EXISTS "{parent}" (id INTEGER PRIMARY KEY)'))
                    included.add(parent)
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_crm_v2_module_cursor_pagination_and_create() -> None:
    from src.platform.modules.crm.repository import SqlAlchemyCrmRepository
    from src.platform.modules.crm.service import CrmService

    engine, maker = await _make_sqlite_db([SalesAccount.__table__, SalesContact.__table__])
    try:
        async with maker() as session:
            svc = CrmService(SqlAlchemyCrmRepository(session))
            ids = []
            for idx in range(3):
                acc = await svc.create_account(
                    name=f"Aero Corp {idx}",
                    domain=f"aero{idx}.in",
                    industry="Aerospace",
                    city="Bengaluru",
                )
                ids.append(acc.id)
            await session.flush()

            page1, total = await svc.list_accounts(limit=2, cursor=None)
            assert total == 3
            assert [a.id for a in page1] == [ids[2], ids[1]]

            page2, _ = await svc.list_accounts(limit=2, cursor=page1[-1].id)
            assert [a.id for a in page2] == [ids[0]]

            contact = await svc.create_contact(
                account_id=ids[0],
                full_name="Asha Rao",
                email="asha@aero0.in",
                title="VP Engineering",
            )
            assert contact.account_id == ids[0]
            assert contact.email == "asha@aero0.in"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_fundraising_v2_module_cursor_pagination_and_create() -> None:
    from src.platform.modules.fundraising.repository import SqlAlchemyFundraisingRepository
    from src.platform.modules.fundraising.service import FundraisingService

    engine, maker = await _make_sqlite_db(
        [InvestorFirm.__table__, InvestorPerson.__table__, FundraisingRound.__table__]
    )
    try:
        async with maker() as session:
            svc = FundraisingService(SqlAlchemyFundraisingRepository(session))
            ids = []
            for idx in range(3):
                firm = await svc.create_firm(
                    name=f"DeepTech Fund {idx}",
                    website=f"https://dtfund{idx}.vc",
                    investor_type="vc",
                    headquarters="Bengaluru",
                )
                ids.append(firm.id)
            await session.flush()

            page1, total = await svc.list_firms(limit=2, cursor=None)
            assert total == 3
            assert [f.id for f in page1] == [ids[2], ids[1]]

            page2, _ = await svc.list_firms(limit=2, cursor=page1[-1].id)
            assert [f.id for f in page2] == [ids[0]]

            person = await svc.create_person(
                firm_id=ids[0],
                full_name="Vikram Sen",
                work_email="vikram@dtfund0.vc",
                title="Partner",
            )
            assert person.firm_id == ids[0]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_grants_v2_module_lists_applications_and_budget_summary() -> None:
    from decimal import Decimal
    from datetime import date
    from src.platform.modules.grants.repository import SqlAlchemyGrantsRepository
    from src.platform.modules.grants.service import GrantsService

    engine, maker = await _make_sqlite_db(
        [GrantApplication.__table__, GrantBudgetLine.__table__, GrantExpense.__table__]
    )
    try:
        async with maker() as session:
            app_row = GrantApplication(
                programme="iDEX DISC",
                funder="MoD",
                amount_requested=Decimal("15000000"),
                amount_awarded=Decimal("15000000"),
            )
            session.add(app_row)
            await session.flush()
            bl = GrantBudgetLine(
                application_id=app_row.id,
                category="Prototyping",
                amount=Decimal("5000000"),
            )
            session.add(bl)
            await session.flush()
            session.add(
                GrantExpense(
                    application_id=app_row.id,
                    budget_line_id=bl.id,
                    amount=Decimal("1250000"),
                    spent_on=date(2026, 12, 1),
                    document="INV-001",
                    recorded_by="founder",
                )
            )
            await session.flush()

            svc = GrantsService(SqlAlchemyGrantsRepository(session))
            items, total = await svc.list_applications(limit=10, cursor=None)
            assert total == 1
            assert items[0].programme == "iDEX DISC"

            summary = await svc.get_budget_summary(app_row.id)
            assert summary.sanctioned_total == Decimal("5000000")
            assert summary.spent_total == Decimal("1250000")
            assert summary.remaining_total == Decimal("3750000")
    finally:
        await engine.dispose()


def test_discovery_v2_providers_and_all_new_v2_routes_registered_with_strict_models() -> None:
    from typing import get_args, get_origin
    from pydantic import BaseModel

    def _is_pydantic(tp: object) -> bool:
        if isinstance(tp, type) and issubclass(tp, BaseModel):
            return True
        if get_origin(tp) is list:
            args = get_args(tp)
            return bool(args) and isinstance(args[0], type) and issubclass(args[0], BaseModel)
        return False

    mod = create_default_platform_module()
    v2_paths = {
        r.path: getattr(r, "response_model", None)
        for rtr in mod.routers
        for r in rtr.routes
        if getattr(r, "path", "").startswith("/api/v2/")
    }
    for expected_path in (
        "/api/v2/crm/accounts",
        "/api/v2/crm/contacts",
        "/api/v2/fundraising/firms",
        "/api/v2/fundraising/people",
        "/api/v2/fundraising/rounds",
        "/api/v2/grants/applications",
        "/api/v2/grants/applications/{application_id}/summary",
        "/api/v2/discovery/providers",
        "/api/v2/discovery/search",
    ):
        assert expected_path in v2_paths, f"Missing Phase 6 v2 route: {expected_path}"
        assert _is_pydantic(v2_paths[expected_path]), f"{expected_path} missing Pydantic response_model"
