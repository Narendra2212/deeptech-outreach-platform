"""The front page and search. Each caller sees only what their roles cover."""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from src.compliance.models import FilingState, Obligation
from src.compliance.service import attention, today as company_today, visible
from src.config.constants import TERMINAL_TARGET_STAGES, CommitmentStatus, MessageState, RoundStatus
from src.core.enums import ApprovalState, WorkState
from src.core.models import ApprovalRequest, WorkItem
from src.core.work import CLOSED
from src.dashboard.backend.deps import Caller, Session
from src.database.models import (
    Commitment,
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
)
from src.database.types import utcnow
from src.grants.models import GrantApplication, GrantState
from src.outreach.campaigns import AREA
from src.outreach.models import Campaign, CampaignState
from src.reports.models import WeeklyReport
from src.sales.enums import LeadStage, OpportunityStage, OrderState, TenderState
from src.sales.models import (
    CustomerOrder,
    Product,
    SalesAccount,
    SalesContact,
    SalesDocument,
    SalesLead,
    SalesOpportunity,
    Tender,
)

router = APIRouter(prefix="/api", tags=["overview"])


async def _count(session, model, *conditions) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


@router.get("/overview")
async def overview(session: Session, caller: Caller):
    """Figures that call for attention, each with a link to the records behind it."""
    today, now = date.today(), utcnow()
    tiles: list[dict[str, Any]] = []

    def tile(label: str, value: Any, link: str, sub: str = "", *, alert: bool = False) -> None:
        tiles.append(
            {"label": label, "value": value, "sub": sub, "link": link, "alert": bool(alert)}
        )

    waiting = await _count(
        session,
        ApprovalRequest,
        ApprovalRequest.state == ApprovalState.PENDING,
        ApprovalRequest.permission.in_(caller.permissions),
        or_(
            ApprovalRequest.requested_by != caller.name,
            ApprovalRequest.allow_self_approval.is_(True),
        ),
    )
    tile("Waiting for your approval", waiting, "#/inbox", alert=waiting)
    if caller.user_id:
        mine = (WorkItem.assignee_id == caller.user_id, WorkItem.state.not_in(CLOSED))
        late = await _count(session, WorkItem, *mine, WorkItem.due_at < now)
        tile("My open tasks", await _count(session, WorkItem, *mine), "#/inbox", f"{late} overdue")
    if caller.can("reports.approve"):
        report = await session.scalar(
            select(WeeklyReport).order_by(WeeklyReport.week_start.desc()).limit(1)
        )
        if report and not report.reviewed_at:
            tile("Weekly report to review", f"{report.week_end:%d %b}", f"#/weekly/{report.id}",
                 "week ending", alert=True)  # fmt: skip
    blocked = await _count(session, WorkItem, WorkItem.state == WorkState.BLOCKED)
    if blocked:
        tile("Blocked tasks", blocked, "#/inbox", alert=True)

    if caller.can("sales.read"):
        open_stages = SalesOpportunity.stage.not_in(
            [OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE]
        )
        late = await _count(
            session, SalesOpportunity, open_stages, SalesOpportunity.expected_close_on < today
        )
        tile(
            "Open opportunities",
            await _count(session, SalesOpportunity, open_stages),
            "#/sales/opportunities",
            f"{late} past their expected close",
            alert=late,
        )
        worked = SalesLead.stage.not_in([LeadStage.CONVERTED, LeadStage.LOST, LeadStage.NURTURE])
        due = await _count(session, SalesLead, worked, SalesLead.next_follow_up_on <= today)
        tile("Leads being worked", await _count(session, SalesLead, worked), "#/sales/leads",
             f"{due} follow-ups due", alert=due)  # fmt: skip
        deciding = Tender.state.in_(
            [TenderState.IDENTIFIED, TenderState.ASSESSED, TenderState.BIDDING]
        )
        soon = await _count(
            session, Tender, deciding, Tender.closes_on.between(today, today + timedelta(days=14))
        )
        tile("Tenders closing in 14 days", soon, "#/sales/tenders", alert=soon)
        live = CustomerOrder.state.in_([OrderState.RECORDED, OrderState.CONFIRMED])
        late = await _count(session, CustomerOrder, live, CustomerOrder.deliver_by < today)
        tile("Orders to deliver", await _count(session, CustomerOrder, live), "#/sales/orders",
             f"{late} late", alert=late)  # fmt: skip

    if caller.can("compliance.read"):
        items = (await session.scalars(visible(caller))).unique().all()
        flags = [attention(item, company_today()) for item in items]
        late = sum("overdue" in f or "expired" in f for f in flags)
        soon = sum("due_soon" in f or "renewal_due" in f for f in flags)
        tile("Compliance overdue", late, "#/compliance", f"{soon} due soon", alert=late)
        reviews = sum(
            item.reviewer_id == caller.user_id
            and any(filing.state == FilingState.PREPARED for filing in item.filings)
            for item in items
            if caller.user_id
        )
        if reviews:
            tile("Filings to review", reviews, "#/compliance", alert=True)

    if caller.can("fundraising.read"):
        for round_ in await session.scalars(
            select(FundraisingRound).where(FundraisingRound.status == RoundStatus.ACTIVE)
        ):
            signed = await session.scalar(
                select(func.sum(Commitment.amount)).where(
                    Commitment.round_id == round_.id,
                    Commitment.status.in_([CommitmentStatus.SIGNED, CommitmentStatus.WIRED]),
                )
            )
            tile(f"{round_.name}: signed", f"{round_.currency} {signed or 0:,.0f}",
                 f"#/fundraising/rounds/{round_.id}",
                 f"of {round_.target_amount or 0:,.0f} being raised")  # fmt: skip
        due = await _count(session, InvestorTarget, InvestorTarget.next_action_at <= now,
                           InvestorTarget.stage.not_in(TERMINAL_TARGET_STAGES))  # fmt: skip
        tile("Investor follow-ups due", due, "#/fundraising/rounds", alert=due)
        soon = await _count(
            session,
            GrantApplication,
            GrantApplication.state.in_([GrantState.PREPARING, GrantState.PENDING_APPROVAL]),
            GrantApplication.closes_on.between(today, today + timedelta(days=21)),
        )
        tile("Grants closing in 21 days", soon, "#/grants/applications", alert=soon)
        messages = await _count(
            session,
            OutreachMessage,
            OutreachMessage.sales_contact_id.is_(None),
            OutreachMessage.state == MessageState.DRAFT,
        )
        tile("Investor messages in draft", messages, "#/fundraising/messages")

    mine = [a for a, area in AREA.items() if caller.can(f"{area}.read")]
    if mine:
        running = await _count(
            session, Campaign, Campaign.audience.in_(mine), Campaign.state == CampaignState.ACTIVE
        )
        paused = await _count(
            session, Campaign, Campaign.audience.in_(mine), Campaign.state == CampaignState.PAUSED
        )
        tile("Email campaigns running", running, "#/campaigns", f"{paused} paused", alert=paused)
    return {"tiles": tiles, "as_of": now}


#: What search looks in: permission, model, columns to match, label and link.
_SEARCHED = (
    ("sales.read", SalesAccount, ("name", "domain"), "name", "Account", "#/sales/accounts/{id}"),
    ("sales.read", SalesContact, ("full_name", "email"), "full_name", "Contact",
     "#/sales/accounts/{account_id}"),
    ("sales.read", SalesLead, ("title",), "title", "Lead", "#/sales/leads/{id}"),
    ("sales.read", SalesOpportunity, ("name",), "name", "Opportunity",
     "#/sales/opportunities/{id}"),
    ("sales.read", SalesDocument, ("number", "title"), "number", "Document",
     "#/sales/opportunities/{opportunity_id}"),
    ("sales.read", CustomerOrder, ("po_number",), "po_number", "Order", "#/sales/orders"),
    ("sales.read", Tender, ("title", "reference", "buyer"), "title", "Tender", "#/sales/tenders"),
    ("sales.read", Product, ("sku", "name"), "name", "Product", "#/sales/products"),
    # Not for outside professionals, who see only some of these.
    ("compliance.write", Obligation, ("requirement", "rule"), "requirement", "Compliance",
     "#/compliance/items/{id}"),
    ("fundraising.read", InvestorFirm, ("name",), "name", "Investor",
     "#/fundraising/investors/{id}"),
    ("fundraising.read", InvestorPerson, ("full_name", "work_email"), "full_name", "Investor person",
     "#/fundraising/investors/{firm_id}"),
    ("fundraising.read", GrantApplication, ("programme", "funder", "reference"), "programme",
     "Grant", "#/grants/applications/{id}"),
)  # fmt: skip


@router.get("/search")
async def search(
    session: Session, caller: Caller, q: Annotated[str, Query(min_length=2, max_length=200)]
):
    results = []
    for permission, model, columns, title, label, link in _SEARCHED:
        if not caller.can(permission):
            continue
        rows = await session.scalars(
            select(model)
            .where(or_(*(getattr(model, c).icontains(q, autoescape=True) for c in columns)))
            .limit(8)
        )
        for row in rows.unique():
            keys = {
                k: getattr(row, k, None) for k in ("id", "account_id", "opportunity_id", "firm_id")
            }
            results.append(
                {
                    "type": label,
                    "title": getattr(row, title),
                    "link": link.format(**keys).removesuffix("/None"),
                }
            )
    return {"items": results}
