"""Tests for Excel/CSV import hardening and safe recipient deletion/clearing.

Uses an in-memory SQLite database with SQLite foreign-key enforcement enabled and
the exact campaign/CRM/investor ORM tables so NOT NULL, UNIQUE, and FK constraints
are verified without needing a live Postgres server.
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import openpyxl
import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import DispatchStatus
from src.database.models import (
    Base,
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
from src.platform.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.domain import CampaignStepVO
from src.platform.modules.campaigns.repository import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemyDispatchJobRepository,
    SqlAlchemySendingPolicyRepository,
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)
from src.platform.outbox.models import CampaignDispatchJob, OutboxEvent
from src.platform.providers.mail.base import InboundReplyRecord, MailSendReceipt
from src.platform.utils.excel_parser import parse_recipient_sheet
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

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        thread_id: str | None = None,
        reply_to: str | None = None,
        references: str | None = None,
        unsubscribe_url: str | None = None,
    ) -> MailSendReceipt:
        return MailSendReceipt(
            provider="fake_mail",
            provider_message_id="msg-1",
            thread_id="thr-1",
        )

    async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
        return []


async def _make_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        included = {t.name for t in _TEST_TABLES}
        for tbl in _TEST_TABLES:
            for fk in tbl.foreign_keys:
                parent_name = fk.column.table.name
                if parent_name not in included:
                    await conn.execute(
                        text(f'CREATE TABLE IF NOT EXISTS "{parent_name}" (id INTEGER PRIMARY KEY)')
                    )
                    included.add(parent_name)
        await conn.run_sync(Base.metadata.create_all, tables=_TEST_TABLES)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _build_xlsx(headers: list[str], rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_corrupt_xlsx_raises_validation_error_not_500() -> None:
    with pytest.raises(ValidationError, match="Could not read Excel workbook"):
        parse_recipient_sheet("broken.xlsx", b"not-a-valid-zip-or-xlsx")


def test_vc_column_aliases_and_safe_length_truncation() -> None:
    long_name = "Dr. " + ("A" * 300)
    long_fund = "DeepTech Capital " + ("X" * 350)
    long_subject = "Intro " + ("S" * 600)
    payload = _build_xlsx(
        ["Email ID", "Partner", "Fund", "Designation", "Subject", "Thesis"],
        [[
            "partner@specialeinvest.com",
            long_name,
            long_fund,
            "Managing Partner " + ("R" * 250),
            long_subject,
            "Space propulsion",
        ]],
    )
    parsed = parse_recipient_sheet("vcs.xlsx", payload)
    assert len(parsed.invalid_rows) == 0
    assert len(parsed.valid_rows) == 1
    row = parsed.valid_rows[0]
    assert row.email == "partner@specialeinvest.com"
    assert len(row.full_name) <= 200
    assert len(row.organization) <= 280
    assert row.role is not None and len(row.role) <= 200
    assert row.subject is not None and len(row.subject) <= 480
    assert row.extra.get("thesis") == "Space propulsion"


@pytest.mark.asyncio
async def test_excel_import_handles_investors_and_multiple_freemail_crm_rows() -> None:
    engine, maker = await _make_session_factory()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
            tracking = CampaignTrackingService(
                campaigns=campaigns,
                tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
                suppressions=suppressions,
                mail_sender=_FakeMail(),
            )

            # 1) Investors campaign with VC alias headers
            inv_camp = await campaigns.create_campaign(
                name="Seed VCs",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Aerora x {{company}}", "Hi {{name}}, {{note}}")],
            )
            inv_xlsx = _build_xlsx(
                ["Email ID", "Partner Name", "VC Fund", "Title", "Focus"],
                [
                    ["alice@pi-ventures.in", "Alice Rao", "pi Ventures", "Partner", "DeepTech"],
                    ["bob@gmail.com", "Bob Angel", "", "Angel", "Robotics"],
                ],
            )
            inv_res = await tracking.import_excel(inv_camp.id or 0, filename="vcs.xlsx", content=inv_xlsx)
            assert inv_res["imported"] == 2
            assert inv_res["invalid_count"] == 0

            # 2) Customers campaign with two different people on gmail.com (must NOT collide on SalesAccount.domain)
            crm_camp = await campaigns.create_campaign(
                name="Customer Leads",
                audience="customers",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Hello {{company}}", "Hi {{name}}")],
            )
            crm_xlsx = _build_xlsx(
                ["Email", "Name", "Company", "Role"],
                [
                    ["buyer1@gmail.com", "Buyer One", "Alpha Aero", "CTO"],
                    ["buyer2@gmail.com", "Buyer Two", "Beta Systems", "VP Eng"],
                ],
            )
            crm_res = await tracking.import_excel(crm_camp.id or 0, filename="leads.xlsx", content=crm_xlsx)
            assert crm_res["imported"] == 2
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_delete_single_and_clear_unsent_preserves_sent_audit_rows() -> None:
    engine, maker = await _make_session_factory()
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
                dispatch_jobs=SqlAlchemyDispatchJobRepository(session),
            )
            camp = await campaigns.create_campaign(
                name="Excel Cleanup Test",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Hello {{company}}", "Hi {{name}}")],
            )
            xlsx = _build_xlsx(
                ["Email", "Name", "Fund"],
                [
                    ["sent-vc@fund1.vc", "Sent VC", "Fund One"],
                    ["unsent-1@fund2.vc", "Unsent One", "Fund Two"],
                    ["unsent-2@fund3.vc", "Unsent Two", "Fund Three"],
                ],
            )
            await tracking.import_excel(camp.id or 0, filename="batch.xlsx", content=xlsx)
            await session.flush()

            records = await tracking.list_tracking_records(camp.id or 0)
            by_email = {r.email: r for r in records}
            assert len(by_email) == 3

            # Mark sent-vc@fund1.vc as SENT in SendLedger
            await tracking_repo.approve_campaign_messages(camp.id or 0, approver="founder")
            sent_msg = await session.scalar(
                select(OutreachMessage).where(
                    OutreachMessage.campaign_recipient_id == by_email["sent-vc@fund1.vc"].recipient_id
                )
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

            # 1) Attempting to delete an already-sent recipient must raise 409 ConflictError
            with pytest.raises(ConflictError):
                await tracking.delete_recipient(
                    campaign_id=camp.id or 0,
                    recipient_id=by_email["sent-vc@fund1.vc"].recipient_id,
                )

            # 2) Deleting a missing recipient raises 404 NotFoundError
            with pytest.raises(NotFoundError):
                await tracking.delete_recipient(campaign_id=camp.id or 0, recipient_id=999999)

            # 3) Deleting a single unsent recipient succeeds and removes its message & approvals
            del_one = await tracking.delete_recipient(
                campaign_id=camp.id or 0,
                recipient_id=by_email["unsent-1@fund2.vc"].recipient_id,
            )
            assert del_one["deleted"] is True

            # 4) Clear unsent removes the remaining unsent recipient while preserving the sent row
            cleared = await tracking.clear_unsent_recipients(campaign_id=camp.id or 0)
            assert cleared["deleted"] == 1
            assert cleared["kept_sent"] == 1

            remaining = await tracking.list_tracking_records(camp.id or 0)
            assert [r.email for r in remaining] == ["sent-vc@fund1.vc"]
            await session.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ai_agent_is_blocked_from_deleting_or_clearing_recipients() -> None:
    engine, maker = await _make_session_factory()
    try:
        async with maker() as session:
            campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
            suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
            policies = SendingPolicyService(SqlAlchemySendingPolicyRepository(session))
            tracking = CampaignTrackingService(
                campaigns=campaigns,
                tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
                suppressions=suppressions,
                mail_sender=_FakeMail(),
            )
            controller = CampaignController(
                campaigns=campaigns,
                suppressions=suppressions,
                policies=policies,
                tracking=tracking,
                agent_client=SimpleNamespace(),  # type: ignore[arg-type]
                guards=AgentGuardrailPipeline(),
            )
            camp = await campaigns.create_campaign(
                name="RBAC Delete Guard",
                audience="investors",
                sender_name="Narendra",
                created_by="founder",
                steps=[CampaignStepVO(1, 0, "Subj", "Body")],
            )
            agent_actor = ActorContext(
                actor_id="agent:atlas",
                kind="agent",
                permissions=frozenset({"fundraising.read", "fundraising.write"}),
            )
            with pytest.raises(ForbiddenError):
                await controller.delete_recipient(camp.id or 0, 1, actor=agent_actor)
            with pytest.raises(ForbiddenError):
                await controller.clear_unsent_recipients(camp.id or 0, actor=agent_actor)
    finally:
        await engine.dispose()
