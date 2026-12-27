"""The front page and search. Each caller sees only what their roles cover."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from src.automation.jobs import JOBS
from src.automation.models import AutomationRun, RunState
from src.banking.models import BankLine
from src.banking.service import waiting as bank_waiting
from src.compliance.models import FilingState, Obligation
from src.compliance.service import attention, today as company_today, visible
from src.config.constants import (
    TERMINAL_TARGET_STAGES,
    CommitmentStatus,
    DispatchStatus,
    MeetingStatus,
    MessageState,
    RoundStatus,
    TargetStage,
)
from src.config.settings import get_settings
from src.core.enums import ApprovalState, WorkState
from src.core.models import ApprovalRequest, WorkItem
from src.core.work import CLOSED
from src.dashboard.backend.deps import Caller, Session
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    Opportunity,
    OutreachMessage,
    SendLedger,
)
from src.database.types import utcnow
from src.documents.models import CompanyDocument
from src.documents.service import coming_up, seen_by
from src.grants.eligibility import Outcome
from src.grants.models import GrantApplication, GrantRule, GrantState
from src.grants.programmes import eligibility_of
from src.investors.models import InvestorActivity
from src.investors.pipeline import PipelineService
from src.marketing.models import ContentOutput, ContentRun, OutputState
from src.marketing.service import due_to_publish
from src.outreach.campaigns import AREA
from src.outreach.models import Campaign, CampaignState
from src.projects.models import Milestone, Project
from src.projects.service import open_milestones
from src.reports.models import WeeklyReport
from src.reports.sections import SHORT_RUNWAY
from src.sales.enums import (
    DocumentState,
    LeadStage,
    OpportunityStage,
    OrderState,
    ReplyClass,
    TenderState,
)
from src.sales.models import (
    CustomerOrder,
    Product,
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesDocument,
    SalesLead,
    SalesOpportunity,
    Tender,
)
from src.spending import service as spending
from src.spending.models import Bill, Purchase, PurchaseState
from src.tax.models import SalesInvoice, TaxProfile
from src.tax.service import summary as tax_summary

router = APIRouter(prefix="/api", tags=["overview"])


async def _count(session, model, *conditions) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def _coming(now: Any) -> tuple[Any, ...]:
    return (InvestorMeeting.starts_at >= now, InvestorMeeting.status != MeetingStatus.CANCELLED)


async def _mail(session, tile, who: str, activity: Any, area: str, now: Any) -> None:
    """What is waiting to be sent, what was sent, and what came back."""
    link = f"#/{area}/messages"
    is_sales = OutreachMessage.sales_contact_id.is_not(None)
    mine = is_sales if area == "sales" else ~is_sales
    drafts = await _count(
        session, OutreachMessage, mine, OutreachMessage.state == MessageState.DRAFT
    )
    ready = await _count(
        session, OutreachMessage, mine, OutreachMessage.state == MessageState.APPROVED
    )
    tile(f"{who} outreach pending", drafts + ready, link, f"{drafts} not approved yet")
    month = now - timedelta(days=30)
    sent = await session.scalar(
        select(func.count())
        .select_from(SendLedger)
        .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
        .where(mine, SendLedger.dispatch_status == DispatchStatus.SENT,
               SendLedger.completed_at > month)
    )  # fmt: skip
    tile(f"{who} outreach sent", sent, link, "in the last 30 days")
    replies = await _count(
        session, activity, activity.occurred_at > month,
        activity.reply_class.is_not(None),
        activity.reply_class.not_in([ReplyClass.BOUNCE, ReplyClass.OUT_OF_OFFICE]),
    )  # fmt: skip
    tile(f"{who} replies", replies, link, "in the last 30 days")


@router.get("/overview")
async def overview(session: Session, caller: Caller):
    """Figures that call for attention, each with a link to the records behind it."""
    today, now = date.today(), utcnow()
    tiles: list[dict[str, Any]] = []

    group = "Today"

    def tile(label: str, value: Any, link: str, sub: str = "", *, alert: bool = False) -> None:
        tiles.append(
            {"group": group, "label": label, "value": value, "sub": sub, "link": link,
             "alert": bool(alert)}
        )  # fmt: skip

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

    if caller.can("settings.read"):
        failed = await _count(
            session,
            AutomationRun,
            AutomationRun.state == RunState.DEAD,
            AutomationRun.job.in_(JOBS),
        )
        tile("Automation failures", failed, "#/automations/problems", "waiting for a person",
             alert=failed)  # fmt: skip
    if caller.can("sales.read"):
        group = "Customers"
        open_stages = SalesOpportunity.stage.not_in(
            [OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE]
        )
        late = await _count(
            session, SalesOpportunity, open_stages, SalesOpportunity.expected_close_on < today
        )
        tile(
            "Open deals",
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

        found = await _count(session, SalesLead)
        week = await _count(session, SalesLead, SalesLead.created_at > now - timedelta(days=7))
        tile("B2B leads discovered", found, "#/sales/leads", f"{week} in the last 7 days")
        ready = await _count(session, SalesLead, SalesLead.stage == LeadStage.QUALIFIED)
        tile("Qualified prospects", ready, "#/sales/leads", "not yet contacted")
        for currency, total, weighted in await session.execute(
            select(
                SalesOpportunity.currency,
                func.sum(SalesOpportunity.expected_value),
                func.sum(SalesOpportunity.expected_value * SalesOpportunity.probability / 100),
            )
            .where(open_stages, SalesOpportunity.expected_value.is_not(None))
            .group_by(SalesOpportunity.currency)
        ):
            tile("Sales pipeline value", f"{currency} {total:,.0f}", "#/sales/opportunities",
                 f"{weighted or 0:,.0f} weighted by probability")  # fmt: skip
        await _mail(session, tile, "Client", SalesActivity, "sales", now)
        meetings = await _count(session, InvestorMeeting, *_coming(now),
                                InvestorMeeting.account_id.is_not(None))  # fmt: skip
        tile("Client meetings scheduled", meetings, "#/meetings")
        out_now = await _count(session, SalesDocument, SalesDocument.state == DocumentState.ISSUED)
        tile("Proposals awaiting an answer", out_now, "#/sales/opportunities")

    if caller.can("compliance.read"):
        group = "Compliance"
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
        group = "Fundraising"
        pipeline = PipelineService(session)
        for round_ in await session.scalars(
            select(FundraisingRound).where(FundraisingRound.status == RoundStatus.ACTIVE)
        ):
            stands = await pipeline.progress(round_.id)
            link = f"#/fundraising/rounds/{round_.id}"

            def money(value: Any, currency: str = round_.currency) -> str:
                return f"{currency} {value or 0:,.0f}"

            tile(f"{round_.name}: target", money(stands.target_amount), link)
            tile(f"{round_.name}: received", money(stands.received), link, "in the bank")
            tile(f"{round_.name}: hard commitments", money(stands.promised), link,
                 "in writing, not yet received")  # fmt: skip
            tile(f"{round_.name}: soft circles", money(stands.amounts[CommitmentStatus.SOFT_CIRCLED]), link,
                 "interest, not money")  # fmt: skip
        first = await _count(
            session, InvestorTarget, InvestorTarget.stage == TargetStage.PRIORITISED
        )
        tile("Priority investors", first, "#/fundraising/rounds", "not yet contacted")
        await _mail(session, tile, "Investor", InvestorActivity, "fundraising", now)
        meetings = await _count(session, InvestorMeeting, *_coming(now),
                                InvestorMeeting.account_id.is_(None))  # fmt: skip
        tile("Investor meetings scheduled", meetings, "#/meetings")
        known = list(
            await session.scalars(
                select(Opportunity).where(Opportunity.id.in_(select(GrantRule.opportunity_id)))
            )
        )
        fits = await eligibility_of(session, known, get_settings())
        qualified = sum(e.outcome == Outcome.ELIGIBLE for e in fits.values())
        possible = sum(e.outcome == Outcome.POTENTIALLY_ELIGIBLE for e in fits.values())
        tile("Qualified grants", qualified, "#/grants", f"{possible} more are possible")
        open_now = GrantApplication.state.in_(
            [GrantState.PREPARING, GrantState.PENDING_APPROVAL, GrantState.SUBMITTED,
             GrantState.CLARIFICATION]
        )  # fmt: skip
        tile("Grant applications in progress", await _count(session, GrantApplication, open_now),
             "#/grants/applications")  # fmt: skip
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

    mine = [a for a, area in AREA.items() if caller.can(f"{area}.read")]
    if mine:
        group = "Campaigns"
        running = await _count(
            session, Campaign, Campaign.audience.in_(mine), Campaign.state == CampaignState.ACTIVE
        )
        paused = await _count(
            session, Campaign, Campaign.audience.in_(mine), Campaign.state == CampaignState.PAUSED
        )
        tile("Email campaigns running", running, "#/campaigns", f"{paused} paused", alert=paused)
    if caller.can("marketing.read"):
        group = "Marketing"
        drafts = await _count(session, ContentOutput, ContentOutput.state == OutputState.DRAFT)
        tile("Content drafts", drafts, "#/marketing", "not sent for approval yet")
        planned = await due_to_publish(session, company_today() + timedelta(days=7))
        late = sum(o.planned_on < company_today() for o, _ in planned)
        tile("Content planned this week", len(planned), "#/marketing/calendar", f"{late} late",
             alert=late)  # fmt: skip
    await _company(session, caller, tiles)
    return {"tiles": tiles, "as_of": now}


async def _company(session, caller, tiles: list[dict[str, Any]]) -> None:
    """Money, milestones and papers."""
    on = company_today()

    def tile(label: str, value: Any, link: str, sub: str = "", *, alert: Any = False) -> None:
        tiles.append({"group": "Company", "label": label, "value": value, "sub": sub,
                      "link": link, "alert": bool(alert)})  # fmt: skip

    if caller.can("finance.read"):
        for held in (await spending.outlook(session))["currencies"]:
            months = held["runway_months"]
            tile(f"Cash, {held['currency']}", f"{Decimal(held['cash']):,.0f}", "#/spending/cash",
                 f"from the balance of {held['balance']['on']}", alert=held["cash"][0] == "-")  # fmt: skip
            tile("Money lasts", f"{months} months" if months else f"over {held['horizon']} months",
                 "#/spending/cash", f"until {held['runs_out']}" if months else "on recorded costs",
                 alert=months and Decimal(months) < SHORT_RUNWAY)  # fmt: skip
    if caller.can("spending.read"):
        due = await spending.bills_due(session, on + timedelta(days=14), caller)
        late = sum((b.due_on or b.billed_on) < on for b in due)
        tile("Bills to pay in 14 days", len(due), "#/spending/bills", f"{late} late", alert=late)
        waiting = await _count(session, Purchase, Purchase.state == PurchaseState.PENDING_APPROVAL,
                               *spending.seen_by(caller, Purchase))  # fmt: skip
        tile("Purchases not ordered yet", waiting, "#/spending/purchases", "approval asked for")
        over = [line for line, _ in await spending.over_budget(session)
                if caller.can("finance.read") or not line.budget.confidential]  # fmt: skip
        if over:
            tile("Budgets overspent", len(over), "#/spending", "categories", alert=True)
    if caller.can("finance.read"):
        lines, _ = await bank_waiting(session)
        if lines:
            tile("Bank lines to explain", lines, "#/banking", "nothing recorded fits them")
    if caller.can("tax.read") and await session.get(TaxProfile, 1):
        todo = await tax_summary(session)
        month = company_today().strftime("%Y-%m")
        late = sum(period < month for period in todo["tds_to_pay"])
        tile("Bills without tax details", todo["bills_to_confirm"], "#/tax/bills", "to confirm")
        if todo["tds_to_pay"]:
            total = sum(todo["tds_to_pay"].values())
            tile("TDS to pay, INR", f"{total:,.0f}", "#/tax/tds", "to the tax office", alert=late)
        if todo["customers_owe"]:
            tile("Customers owe, INR", f"{todo['customers_owe']:,.0f}", "#/tax/invoices",
                 f"{todo['invoices_late']} late", alert=todo["invoices_late"])  # fmt: skip
    if caller.can("projects.read"):
        plan = await open_milestones(session, on + timedelta(days=30))
        late = sum(m.due_on < on for m in plan)
        tile("Milestones due in 30 days", len(plan), "#/projects", f"{late} late", alert=late)
    if caller.can("documents.read"):
        dates = await coming_up(session, caller, on + timedelta(days=60))
        late = sum(day < on for _, day, _ in dates)
        tile("Document dates in 60 days", len(dates), "#/documents", f"{late} passed", alert=late)


#: What search looks in: permission, model, columns to match, label and link.
_SEARCHED = (
    ("sales.read", SalesAccount, ("name", "domain"), "name", "Account", "#/sales/accounts/{id}"),
    (
        "sales.read",
        SalesContact,
        ("full_name", "email"),
        "full_name",
        "Contact",
        "#/sales/accounts/{account_id}",
    ),
    ("sales.read", SalesLead, ("title",), "title", "Lead", "#/sales/leads/{id}"),
    (
        "sales.read",
        SalesOpportunity,
        ("name",),
        "name",
        "Opportunity",
        "#/sales/opportunities/{id}",
    ),
    (
        "sales.read",
        SalesDocument,
        ("number", "title"),
        "number",
        "Document",
        "#/sales/opportunities/{opportunity_id}",
    ),
    ("sales.read", CustomerOrder, ("po_number",), "po_number", "Order", "#/sales/orders"),
    ("sales.read", Tender, ("title", "reference", "buyer"), "title", "Tender", "#/sales/tenders"),
    ("sales.read", Product, ("sku", "name"), "name", "Product", "#/sales/products"),
    # Not for outside professionals, who see only some of these.
    (
        "compliance.write",
        Obligation,
        ("requirement", "rule"),
        "requirement",
        "Compliance",
        "#/compliance/items/{id}",
    ),
    ("marketing.read", ContentRun, ("topic",), "topic", "Content", "#/marketing/briefs/{id}"),
    (
        "fundraising.read",
        InvestorFirm,
        ("name",),
        "name",
        "Investor",
        "#/fundraising/investors/{id}",
    ),
    (
        "fundraising.read",
        InvestorPerson,
        ("full_name", "work_email"),
        "full_name",
        "Investor person",
        "#/fundraising/investors/{firm_id}",
    ),
    (
        "fundraising.read",
        GrantApplication,
        ("programme", "funder", "reference"),
        "programme",
        "Grant",
        "#/grants/applications/{id}",
    ),
    ("projects.read", Project, ("name",), "name", "Project", "#/projects/{id}"),
    ("projects.read", Milestone, ("title",), "title", "Milestone", "#/projects/milestones/{id}"),
    (
        "spending.read",
        Purchase,
        ("title", "vendor", "order_reference"),
        "title",
        "Purchase",
        "#/spending/purchases/{id}",
    ),
    ("tax.read", SalesInvoice, ("number", "customer"), "number", "Invoice", "#/tax/invoices"),
    (
        "finance.read",
        BankLine,
        ("description", "reference"),
        "description",
        "Bank line",
        "#/banking/lines/all",
    ),
    ("spending.read", Bill, ("vendor", "number"), "vendor", "Bill", "#/spending/bills/{id}"),
    (
        "documents.read",
        CompanyDocument,
        ("title", "party", "reference"),
        "title",
        "Company document",
        "#/documents/{id}",
    ),
)

#: Records of these kinds are not all for everyone with the permission.
_HIDDEN = {
    Purchase: lambda by: spending.seen_by(by, Purchase),
    Bill: lambda by: spending.seen_by(by, Bill),
    CompanyDocument: seen_by,
}  # fmt: skip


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
            .where(
                or_(*(getattr(model, c).icontains(q, autoescape=True) for c in columns)),
                *(_HIDDEN[model](caller) if model in _HIDDEN else ()),
            )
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
