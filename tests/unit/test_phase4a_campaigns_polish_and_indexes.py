"""Phase 4A TDD suite: modular repositories, constant-query bulk clear, FK indexes & v2 contracts."""

from __future__ import annotations

import pathlib

import pytest
from fastapi import FastAPI
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import DispatchStatus
from src.database import Base
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.investors.models import InvestorActivity
from src.outreach.models import (
    Campaign,
    CampaignRecipient,
    CampaignStep,
    SendingPolicy,
)
from src.platform.core.module import create_default_platform_module
from src.platform.modules.campaigns.domain import CampaignStepVO
from src.platform.modules.campaigns.repository import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SuppressionService,
)
from src.platform.outbox.models import CampaignDispatchJob, OutboxEvent
from src.platform.providers.mail.base import InboundReplyRecord, MailSendReceipt
from src.platform.utils.excel_parser import ParsedRecipientRow
from src.sales.models import SalesAccount, SalesActivity, SalesContact


_TEST_TABLES = [
    SalesAccount.__table__,
    SalesContact.__table__,
    SalesActivity.__table__,
    InvestorFirm.__table__,
    InvestorPerson.__table__,
    FundraisingRound.__table__,
    InvestorActivity.__table__,
    Campaign.__table__,
    CampaignStep.__table__,
    CampaignRecipient.__table__,
    SendingPolicy.__table__,
    OutreachMessage.__table__,
    OutreachApproval.__table__,
    SendLedger.__table__,
    Suppression.__table__,
    OutboxEvent.__table__,
    CampaignDispatchJob.__table__,
]


class _FakeMail:
    identifier = "fake_mail"
    supports_reply_sync = False

    async def send(self, **kwargs) -> MailSendReceipt:
        return MailSendReceipt(provider="fake_mail", provider_message_id="m1", thread_id="t1")

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        return []


async def _make_sqlite_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        included = {t.name for t in _TEST_TABLES}
        for tbl in _TEST_TABLES:
            for fk in tbl.foreign_keys:
                parent = fk.column.table.name
                if parent not in included:
                    await conn.execute(text(f'CREATE TABLE IF NOT EXISTS "{parent}" (id INTEGER PRIMARY KEY)'))
                    included.add(parent)
        await conn.run_sync(Base.metadata.create_all, tables=_TEST_TABLES)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Task 1: Split campaigns repository into 5 focused modules
# ---------------------------------------------------------------------------


def test_campaigns_repository_split_into_focused_modules() -> None:
    repo_dir = pathlib.Path("src/platform/modules/campaigns/repositories")
    for name in (
        "campaign_repo.py",
        "suppression_repo.py",
        "policy_repo.py",
        "dispatch_job_repo.py",
        "tracking_repo.py",
    ):
        assert (repo_dir / name).exists(), f"Missing focused repository module: {name}"

    facade_lines = len(
        pathlib.Path("src/platform/modules/campaigns/repository.py").read_text(encoding="utf-8").splitlines()
    )
    assert facade_lines <= 60, f"repository.py facade should be <=60 LOC, got {facade_lines}"


# ---------------------------------------------------------------------------
# Task 2: Constant-query bulk clear_unsent_recipients (eliminates N+1)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clear_unsent_recipients_uses_bounded_bulk_queries_not_n_plus_1() -> None:
    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
            tracking_repo = SqlAlchemyCampaignTrackingRepository(session)
            tracking = CampaignTrackingService(
                campaigns=campaigns,
                tracking_repo=tracking_repo,
                suppressions=suppressions,
                mail_sender=_FakeMail(),
            )
            camp = await campaigns.create_campaign(
                name="Bulk Clear Perf",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Hi {{company}}", "Hello {{name}}")],
            )
            rows = [
                ParsedRecipientRow(i + 2, f"vc{i}@fund{i}.vc", f"VC {i}", f"Fund {i}")
                for i in range(12)
            ]
            await tracking.import_parsed_rows(camp.id or 0, rows)
            await tracking_repo.approve_campaign_messages(camp.id or 0, approver="founder")
            await session.flush()

            # Mark recipient 0 as SENT so it must be preserved
            recs = await tracking_repo.list_tracking_records(camp.id or 0)
            sent_rec = recs[0]
            from sqlalchemy import select

            sent_msg = await session.scalar(
                select(OutreachMessage).where(OutreachMessage.campaign_recipient_id == sent_rec.recipient_id)
            )
            assert sent_msg is not None
            approval = await session.scalar(
                select(OutreachApproval).where(OutreachApproval.message_id == sent_msg.id)
            )
            assert approval is not None
            session.add(
                SendLedger(
                    message_id=sent_msg.id,
                    approval_id=approval.id,
                    approval_sha256=approval.content_sha256,
                    recipient_person_id=sent_msg.recipient_person_id,
                    recipient_address=sent_msg.recipient_address,
                    recipient_normalized=sent_msg.recipient_normalized,
                    sequence_step=1,
                    provider="fake_mail",
                    dispatch_status=DispatchStatus.SENT,
                )
            )
            await session.flush()

            # Count SQL statements executed during clear_unsent_recipients across 12 recipients
            sql_count = {"n": 0}

            def _count_sql(*_args, **_kwargs):
                sql_count["n"] += 1

            event.listen(engine.sync_engine, "before_cursor_execute", _count_sql)
            try:
                res = await tracking_repo.clear_unsent_recipients(campaign_id=camp.id or 0)
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", _count_sql)

            assert res == {"deleted": 11, "kept_sent": 1}
            # Bulk implementation executes <= 10 SQL queries total (old N+1 ran ~55 queries for 12 rows!)
            assert sql_count["n"] <= 10, f"Expected <=10 bulk SQL queries, executed {sql_count['n']}"
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Task 3: High-traffic FK indexes in ORM & Alembic migration 20270111_26
# ---------------------------------------------------------------------------


def test_high_traffic_fk_columns_indexed_in_orm_and_migration() -> None:
    expected = [
        ("send_ledger", "approval_id"),
        ("send_ledger", "recipient_person_id"),
        ("outreach_messages", "round_id"),
        ("campaigns", "round_id"),
        ("campaign_recipients", "lead_id"),
        ("campaign_recipients", "target_id"),
        ("campaign_prospects", "lead_id"),
        ("campaign_prospects", "target_id"),
        ("sales_activities", "contact_id"),
        ("grant_expenses", "budget_line_id"),
    ]
    for table_name, col_name in expected:
        tbl = Base.metadata.tables[table_name]
        col = tbl.c[col_name]
        assert col.index is True, f"ORM column {table_name}.{col_name} must declare index=True"

    mig = pathlib.Path("alembic/versions/20270111_26_outreach_and_crm_fk_indexes.py")
    assert mig.exists(), "Missing Alembic migration 20270111_26_outreach_and_crm_fk_indexes.py"
    mig_text = mig.read_text(encoding="utf-8")
    for table_name, col_name in expected:
        assert f"ix_{table_name}_{col_name}" in mig_text

    # Guard against accidental unmigrated index drift on investor_meetings.round_id
    assert Base.metadata.tables["investor_meetings"].c["round_id"].index is not True


# ---------------------------------------------------------------------------
# Task 4: 100% response_model coverage on /api/v2/* & keyset cursor pagination
# ---------------------------------------------------------------------------


def test_every_v2_route_declares_strict_response_model() -> None:
    from typing import get_args, get_origin
    from pydantic import BaseModel

    def _is_pydantic_model(tp: object) -> bool:
        if isinstance(tp, type) and issubclass(tp, BaseModel):
            return True
        if get_origin(tp) is list:
            args = get_args(tp)
            return bool(args) and isinstance(args[0], type) and issubclass(args[0], BaseModel)
        return False

    mod = create_default_platform_module()
    v2_routes = [
        r
        for rtr in mod.routers
        for r in rtr.routes
        if getattr(r, "path", "").startswith("/api/v2/")
    ]
    assert len(v2_routes) >= 35, f"Expected >=35 /api/v2 routes, found {len(v2_routes)}"
    missing = [
        (sorted(r.methods), r.path, getattr(r, "response_model", None))
        for r in v2_routes
        if not _is_pydantic_model(getattr(r, "response_model", None))
    ]
    assert missing == [], f"Every /api/v2 route must declare a Pydantic response_model: {missing}"


@pytest.mark.asyncio
async def test_campaigns_list_supports_keyset_cursor_pagination() -> None:
    engine, maker = await _make_sqlite_db()
    try:
        async with maker() as session:
            repo = SqlAlchemyCampaignRepository(session)
            svc = CampaignService(repo)
            ids = []
            for idx in range(4):
                c = await svc.create_campaign(
                    name=f"Cursor Camp {idx}",
                    audience="investors",
                    sender_name="Narendra",
                    created_by="founder",
                    steps=[CampaignStepVO(1, 0, "Subj", "Body")],
                )
                ids.append(c.id)
            await session.flush()

            # Descending order: page 1 returns newest 2 (ids[3], ids[2])
            page1, total = await repo.list_campaigns(limit=2, cursor=None)
            assert total == 4
            assert [c.id for c in page1] == [ids[3], ids[2]]

            # Page 2 using keyset cursor=<last id from page 1> returns (ids[1], ids[0])
            page2, _ = await repo.list_campaigns(limit=2, cursor=page1[-1].id)
            assert [c.id for c in page2] == [ids[1], ids[0]]
    finally:
        await engine.dispose()
