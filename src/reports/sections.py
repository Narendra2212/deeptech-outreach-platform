"""What goes into the weekly report, read from the live records.

Nothing here is written by a language model, and nothing is estimated. Where a
source did not answer or keeps no such record, the section says so: a missing
figure must never look like a zero.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import AsyncGenerator, Collection
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.banking.service import waiting
from src.compliance.models import Applicability, Obligation
from src.compliance.service import attention, current_filing
from src.config.constants import (
    TERMINAL_TARGET_STAGES,
    CommitmentStatus,
    DispatchStatus,
    FinancialBasis,
    MeetingStatus,
    ReviewStatus,
    RoundStatus,
)
from src.config.settings import Settings
from src.core.enums import ApprovalState, WorkState
from src.core.identity import Principal
from src.core.models import ApprovalRequest, User, WorkItem
from src.core.work import CLOSED
from src.database.models import (
    Commitment,
    DiligenceRequest,
    FinancialPeriod,
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    SendLedger,
)
from src.documents.service import coming_up
from src.erp.client import ErpClient, ErpError, ErpNotConfiguredError, ErpUnavailableError
from src.finance.service import FinancialService
from src.grants.models import GrantApplication, GrantMilestone, GrantState
from src.investors.models import InvestorActivity
from src.investors.pipeline import PipelineService
from src.marketing.channels import CHANNELS
from src.marketing.models import ContentOutput, ContentResult, OutputState
from src.marketing.service import MEASURES, due_to_publish
from src.outreach.campaigns import AREA
from src.outreach.models import Campaign, CampaignState
from src.projects.models import Milestone, MilestoneState
from src.projects.service import open_milestones, problems
from src.sales.enums import (
    ActivityKind,
    Feasibility,
    LeadStage,
    OpportunityStage,
    OrderState,
    ReplyClass,
    TenderState,
)
from src.sales.models import (
    CustomerOrder,
    ProductClaim,
    SalesActivity,
    SalesLead,
    SalesOpportunity,
    Tender,
)
from src.spending.models import Bill, BillPayment
from src.spending.service import bills_due, outlook, over_budget, paid as paid_on
from src.tax.models import TaxProfile
from src.tax.service import summary as tax_summary, unpaid_invoices

#: Runway shorter than this is pointed out.
SHORT_RUNWAY = Decimal(6)
#: An approval that has waited longer than this is pointed out.
SLOW_APPROVAL = timedelta(days=3)

#: The spending part is read by people who may see the finances.
_FINANCE = Principal("weekly-report", frozenset({"finance.read"}))

_NOT_ANSWERS = (ReplyClass.BOUNCE, ReplyClass.OUT_OF_OFFICE)


@dataclass
class Section:
    """One part of the report, and the permission needed to read it.

    An item may need more than its section does. Counts of such items are left
    out, because a count tells on what it counts.
    """

    key: str
    title: str
    needs: str
    figures: list[dict[str, Any]] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    #: What the reader should know about the figures.
    notes: list[str] = field(default_factory=list)
    #: What is missing because a source did not provide it.
    gaps: list[str] = field(default_factory=list)

    def _figure(self, label: str, value: Any, kind: str, alert: bool, **extra: Any) -> None:
        key = ":".join([label, *(str(v) for v in extra.values())])
        self.figures.append(
            {"key": key, "label": label, "value": str(value), "kind": kind, "alert": alert, **extra}
        )

    def count(self, label: str, value: int, *, alert: bool = False) -> None:
        self._figure(label, value, "count", bool(alert and value))

    def money(self, label: str, value: Decimal, currency: str, *, alert: bool = False) -> None:
        self._figure(
            label, Decimal(value).quantize(Decimal("0.01")), "money", alert, currency=currency
        )

    def text(self, label: str, value: Any, *, alert: bool = False) -> None:
        self._figure(label, value, "text", alert)

    def item(
        self,
        text: str,
        detail: str = "",
        link: str | None = None,
        *,
        alert: bool = False,
        needs: str | None = None,
    ) -> None:
        self.items.append(
            {"text": text, "detail": detail, "link": link, "alert": bool(alert), "needs": needs}
        )

    def gap(self, text: str) -> None:
        if text not in self.gaps:
            self.gaps.append(text)


class Erp:
    """ERPNext for this report. A failure becomes a stated gap, not an error."""

    def __init__(self, client: ErpClient | None, company: str, reason: str = ""):
        self.client = client
        self.company = company
        #: Set once it stops answering, so the rest does not wait for it too.
        self.down = reason

    async def _ask(self, section: Section, question: Any) -> Any:
        if self.down:
            section.gap(self.down)
            return None
        try:
            return await question()
        except ErpUnavailableError as exc:
            self.down = str(exc)
            section.gap(self.down)
        except ErpError as exc:
            section.gap(f"ERPNext refused: {exc}")
        return None

    async def rows(
        self, section: Section, doctype: str, fields: list[str], *filters: list, shared=False
    ) -> list[dict[str, Any]] | None:
        """All matching documents, or ``None`` if ERPNext could not say."""
        own = [] if shared else [["company", "=", self.company]]
        return await self._ask(
            section,
            lambda: self.client.list(
                doctype, fields=["name", *fields], filters=[*own, *filters], limit=0
            ),
        )

    async def balances(self, section: Section, on: date) -> dict[str, tuple[Decimal, str]] | None:
        """Bank and cash accounts in the ledger, each with its balance."""
        accounts = await self.rows(
            section,
            "Account",
            ["account_currency"],
            ["account_type", "in", ["Bank", "Cash"]],
            ["is_group", "=", 0],
        )
        if accounts is None:
            return None
        year = await self._ask(section, lambda: self.client.fiscal_year(on))
        if year is None:
            section.gap(f"ERPNext has no financial year covering {on}, so cash is not shown")
            return None
        report = await self._ask(
            section,
            lambda: self.client.report(
                "Trial Balance",
                {
                    "company": self.company,
                    "fiscal_year": year["name"],
                    "from_date": year["year_start_date"],
                    "to_date": str(on),
                },
            ),
        )
        if report is None:
            return None
        closing = {
            row["account"]: _amount(row.get("closing_debit")) - _amount(row.get("closing_credit"))
            for row in report.get("result", [])
            if isinstance(row, dict) and row.get("account")
        }
        # The trial balance is in the company's currency, whatever the account's.
        currency = next(
            (r["currency"] for r in report["result"] if isinstance(r, dict) and r.get("currency")),
            "INR",
        )
        return {a["name"]: (closing.get(a["name"], Decimal(0)), currency) for a in accounts}


@asynccontextmanager
async def open_erp(settings: Settings) -> AsyncGenerator[Erp, None]:
    company = settings.erp_company or settings.company_name
    try:
        client = ErpClient.from_settings(settings)
    except ErpNotConfiguredError:
        yield Erp(None, company, "ERPNext is not connected")
        return
    async with client:
        yield Erp(client, company)


def _amount(value: Any) -> Decimal:
    """ERPNext sends amounts as floating point. Through text, to what it displays."""
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _days(on: date, today: date) -> str:
    gap = (on - today).days
    if gap == 0:
        return "today"
    unit = "day" if abs(gap) == 1 else "days"
    return f"in {gap} {unit}" if gap > 0 else f"{-gap} {unit} late"


def _words(value: Any) -> str:
    return str(value or "").replace("_", " ")


def _erp_link(doctype: str, row: dict[str, Any]) -> str:
    return f"#/erp/{doctype}/{row['name']}"


@dataclass(frozen=True)
class Week:
    start: date
    end: date
    today: date
    now: datetime
    #: The week as naive UTC, matching the stored times.
    since: datetime
    until: datetime

    @classmethod
    def before(cls, now: datetime, zone: ZoneInfo) -> Week:
        """The last full week, Monday to Sunday by the company's calendar."""
        today = now.replace(tzinfo=UTC).astimezone(zone).date()
        start = today - timedelta(days=today.weekday() + 7)
        return cls.of(start, start + timedelta(days=6), now, zone)

    @classmethod
    def of(cls, start: date, end: date, now: datetime, zone: ZoneInfo) -> Week:
        """Any other period, for a paper that covers a month."""

        def utc(day: date) -> datetime:
            local = datetime.combine(day, time(), zone)
            return local.astimezone(UTC).replace(tzinfo=None)

        return cls(
            start=start,
            end=end,
            today=now.replace(tzinfo=UTC).astimezone(zone).date(),
            now=now,
            since=utc(start),
            until=utc(end + timedelta(days=1)),
        )

    def holds(self, column: Any) -> Any:
        return (column >= self.since) & (column < self.until)


class Builder:
    def __init__(self, session: AsyncSession, erp: Erp, week: Week, settings: Settings):
        self.session = session
        self.erp = erp
        self.week = week
        self.settings = settings

    async def build(self, only: Collection[str] | None = None) -> list[dict[str, Any]]:
        parts = [
            (self._decisions, "decisions", "Decisions needed", "reports.read"),
            (self._fundraising, "fundraising", "Fundraising", "fundraising.read"),
            (self._grants, "grants", "Grants", "fundraising.read"),
            (self._sales, "sales", "Sales and expected revenue", "sales.read"),
            (self._marketing, "marketing", "Marketing", "marketing.read"),
            (self._cash, "cash", "Cash and runway", "finance.read"),
            (self._spending, "spending", "Spending and budgets", "finance.read"),
            (self._tax, "tax", "Bank, GST and TDS", "finance.read"),
            (self._procurement, "procurement", "Purchasing", "procurement.read"),
            (self._inventory, "inventory", "Stock shortages", "inventory.read"),
            (self._projects, "projects", "Projects and milestones", "projects.read"),
            (self._engineering, "engineering", "Engineering risks", "manufacturing.read"),
            (self._production, "production", "Production", "manufacturing.read"),
            (self._customers, "customers", "Customer issues", "sales.read"),
            (self._documents, "documents", "Company documents", "documents.read"),
            # Names people and what they are late with.
            (self._people, "people", "People and workload", "projects.approve"),
            (self._compliance, "compliance", "Compliance", "compliance.write"),
        ]
        done = []
        for fill, key, title, needs in parts:
            if only is not None and key not in only:
                continue
            section = Section(key, title, needs)
            await fill(section)
            done.append(asdict(section))
        return done

    async def _count(self, model: Any, *conditions: Any) -> int:
        query = select(func.count()).select_from(model).where(*conditions)
        return await self.session.scalar(query) or 0

    async def _sent(self, *whose: Any) -> int:
        return (
            await self.session.scalar(
                select(func.count(SendLedger.id))
                .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
                .where(
                    SendLedger.dispatch_status == DispatchStatus.SENT,
                    self.week.holds(SendLedger.completed_at),
                    *whose,
                )
            )
            or 0
        )

    async def _replies(self, model: Any) -> int:
        return await self._count(
            model,
            model.kind == ActivityKind.EMAIL_REPLY,
            self.week.holds(model.occurred_at),
            func.coalesce(model.reply_class, ReplyClass.UNCLEAR).not_in(_NOT_ANSWERS),
        )

    # -- decisions -------------------------------------------------------------

    async def _decisions(self, s: Section) -> None:
        """Each item carries its own permission; nobody is told of the others."""
        now, today = self.week.now, self.week.today
        for request in await self.session.scalars(
            select(ApprovalRequest)
            .where(ApprovalRequest.state == ApprovalState.PENDING)
            .order_by(ApprovalRequest.created_at)
        ):
            waited = (now - request.created_at).days
            s.item(
                request.summary,
                f"Approval asked for by {request.requested_by}, "
                + (f"waiting {waited} days" if waited > 1 else "just asked"),
                "#/inbox",
                alert=now - request.created_at > SLOW_APPROVAL,
                needs=request.permission,
            )
        for period in await self.session.scalars(
            select(FinancialPeriod)
            .where(
                FinancialPeriod.basis == FinancialBasis.ACTUAL,
                FinancialPeriod.review_status.in_([ReviewStatus.DRAFT, ReviewStatus.UNDER_REVIEW]),
            )
            .order_by(FinancialPeriod.month)
        ):
            s.item(
                f"Approve or reject the accounts for {period.month}",
                "Not used in burn or runway until approved",
                "#/finance",
                needs="finance.approve",
            )
        for tender in (
            await self.session.scalars(
                select(Tender)
                .where(
                    Tender.state.in_([TenderState.IDENTIFIED, TenderState.ASSESSED]),
                    Tender.closes_on.between(today, today + timedelta(days=21)),
                )
                .order_by(Tender.closes_on)
            )
        ).unique():
            s.item(
                f"Bid or not: {tender.title}",
                f"{tender.buyer}, closes {_days(tender.closes_on, today)}",
                "#/sales/tenders",
                alert=tender.closes_on <= today + timedelta(days=7),
                needs="sales.approve",
            )
        for campaign in await self.session.scalars(
            select(Campaign).where(Campaign.state == CampaignState.PAUSED).order_by(Campaign.id)
        ):
            s.item(
                f"Resume or cancel the campaign {campaign.name}",
                campaign.paused_reason or "",
                f"#/campaigns/{campaign.id}",
                needs=f"{AREA[campaign.audience]}.approve",
            )
        for sales, area in ((True, "sales"), (False, "fundraising")):
            whose = OutreachMessage.sales_contact_id
            unclear = await self.session.scalar(
                select(func.count(SendLedger.id))
                .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
                .where(
                    SendLedger.dispatch_status == DispatchStatus.AMBIGUOUS,
                    whose.is_not(None) if sales else whose.is_(None),
                )
            )
            if unclear:
                s.item(
                    f"Say whether {unclear} emails went out",
                    "Sending was interrupted. They are not sent again until someone checks.",
                    f"#/{area}/messages",
                    alert=True,
                    needs=f"{area}.approve",
                )
        for task in await self.session.scalars(
            select(WorkItem).where(WorkItem.state == WorkState.BLOCKED).order_by(WorkItem.id)
        ):
            s.item(f"Unblock: {task.title}", "", "#/inbox", alert=True, needs="projects.approve")

    # -- fundraising and grants ------------------------------------------------

    async def _fundraising(self, s: Section) -> None:
        week = self.week
        pipeline = PipelineService(self.session)
        rounds = list(
            await self.session.scalars(
                select(FundraisingRound)
                .where(FundraisingRound.status == RoundStatus.ACTIVE)
                .order_by(FundraisingRound.id)
            )
        )
        if not rounds:
            s.notes.append("No round is active")
        for round_ in rounds:
            progress = await pipeline.progress(round_.id)
            received = await self.session.scalar(
                select(func.coalesce(func.sum(Commitment.amount), 0)).where(
                    Commitment.round_id == round_.id, Commitment.status == CommitmentStatus.WIRED
                )
            )
            goal = progress.target_amount
            s.money(f"{round_.name}: signed", progress.hard_committed, round_.currency)
            s.money(f"{round_.name}: received", received, round_.currency)
            s.count(f"{round_.name}: investors being worked", progress.active_targets)
            share = f", {progress.hard_pct:.0%} signed" if progress.hard_pct is not None else ""
            s.item(
                round_.name,
                (f"Raising {round_.currency} {goal:,.0f}" if goal else "No target set") + share,
                f"#/fundraising/rounds/{round_.id}",
            )
        s.count(
            "Investor meetings held in the week",
            await self._count(
                InvestorMeeting,
                week.holds(InvestorMeeting.starts_at),
                InvestorMeeting.account_id.is_(None),
                InvestorMeeting.status != MeetingStatus.CANCELLED,
                InvestorMeeting.outcome_note.is_not(None),
            ),
        )
        s.count(
            "Emails to investors in the week",
            await self._sent(OutreachMessage.sales_contact_id.is_(None)),
        )
        s.count("Investor replies in the week", await self._replies(InvestorActivity))

        named = (
            select(func.coalesce(InvestorFirm.name, InvestorPerson.full_name), InvestorTarget)
            .select_from(InvestorTarget)
            .outerjoin(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
            .outerjoin(InvestorPerson, InvestorPerson.id == InvestorTarget.person_id)
        )
        due = (
            await self.session.execute(
                named.where(
                    InvestorTarget.next_action_at <= week.now,
                    InvestorTarget.stage.not_in(TERMINAL_TARGET_STAGES),
                ).order_by(InvestorTarget.next_action_at)
            )
        ).all()
        s.count("Investor follow-ups due", len(due), alert=True)
        for name, target in due:
            s.item(
                f"Follow up with {name}",
                _days(target.next_action_at.date(), week.today),
                f"#/fundraising/targets/{target.id}",
                alert=True,
            )
        for meeting in await self.session.scalars(
            select(InvestorMeeting)
            .where(
                InvestorMeeting.starts_at.between(week.now, week.now + timedelta(days=7)),
                InvestorMeeting.account_id.is_(None),
                InvestorMeeting.status != MeetingStatus.CANCELLED,
            )
            .order_by(InvestorMeeting.starts_at)
        ):
            s.item(
                meeting.title,
                f"Meeting {meeting.starts_at:%d %b, %H:%M} UTC",
                f"#/fundraising/targets/{meeting.target_id}" if meeting.target_id else None,
            )
        for request in await self.session.scalars(
            select(DiligenceRequest)
            .where(DiligenceRequest.provided_at.is_(None), DiligenceRequest.due_at < week.now)
            .order_by(DiligenceRequest.due_at)
        ):
            s.item(
                f"Send to the investor: {request.item}",
                _days(request.due_at.date(), week.today),
                f"#/fundraising/targets/{request.target_id}",
                alert=True,
            )

    async def _grants(self, s: Section) -> None:
        today = self.week.today
        live = [
            GrantState.PREPARING,
            GrantState.PENDING_APPROVAL,
            GrantState.SUBMITTED,
            GrantState.CLARIFICATION,
            GrantState.AWARDED,
        ]
        items = list(
            await self.session.scalars(
                select(GrantApplication)
                .where(GrantApplication.state.in_(live))
                .order_by(GrantApplication.closes_on.asc().nulls_last(), GrantApplication.id)
            )
        )
        writing = (GrantState.PREPARING, GrantState.PENDING_APPROVAL)
        s.count("Applications being prepared", sum(a.state in writing for a in items))
        s.count(
            "Waiting for the funder",
            sum(a.state in (GrantState.SUBMITTED, GrantState.CLARIFICATION) for a in items),
        )
        s.count("Awarded and running", sum(a.state == GrantState.AWARDED for a in items))
        for a in items:
            closes = a.closes_on if a.state in writing else None
            s.item(
                a.programme,
                f"{_words(a.state).capitalize()}, {a.funder}"
                + (f", closes {closes} ({_days(closes, today)})" if closes else ""),
                f"#/grants/applications/{a.id}",
                alert=a.state == GrantState.CLARIFICATION
                or (closes is not None and closes <= today + timedelta(days=14)),
            )
        rows = await self.session.execute(
            select(GrantMilestone, GrantApplication.programme)
            .join(GrantApplication, GrantApplication.id == GrantMilestone.application_id)
            .where(
                GrantApplication.state == GrantState.AWARDED,
                GrantMilestone.completed_on.is_(None),
                GrantMilestone.due_on <= today + timedelta(days=30),
            )
            .order_by(GrantMilestone.due_on)
        )
        for milestone, programme in rows:
            s.item(
                f"Milestone: {milestone.title}",
                f"{programme}, due {milestone.due_on} ({_days(milestone.due_on, today)})",
                f"#/grants/applications/{milestone.application_id}",
                alert=milestone.due_on <= today + timedelta(days=7),
            )

    # -- customers -------------------------------------------------------------

    async def _sales(self, s: Section) -> None:
        week, today = self.week, self.week.today
        closed = (OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE)
        deals = list(
            (
                await self.session.scalars(
                    select(SalesOpportunity)
                    .where(SalesOpportunity.stage.not_in(closed))
                    .order_by(SalesOpportunity.expected_close_on.asc().nulls_last())
                )
            ).unique()
        )
        s.count("Open opportunities", len(deals))
        soon = today + timedelta(days=30)
        totals: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0)] * 3)
        for deal in deals:
            if deal.expected_value is None:
                continue
            weighted = deal.expected_value * deal.probability / 100
            due = deal.expected_close_on is not None and today <= deal.expected_close_on <= soon
            row = totals[deal.currency]
            row[0] += deal.expected_value
            row[1] += weighted
            row[2] += weighted if due else 0
        for currency, (value, weighted, near) in sorted(totals.items()):
            s.money("Open pipeline", value, currency)
            s.money("Pipeline weighted by probability", weighted, currency)
            s.money("Of that, expected to close in 30 days", near, currency)
        if totals:
            s.notes.append(
                "Expected revenue is each opportunity's own estimate times its probability. "
                "It is not income."
            )
        without = sum(d.expected_value is None for d in deals)
        if without:
            s.notes.append(f"{without} open opportunities have no value and are not in the totals")

        orders = await self.session.execute(
            select(CustomerOrder.currency, func.sum(CustomerOrder.amount))
            .where(
                week.holds(CustomerOrder.created_at), CustomerOrder.state != OrderState.CANCELLED
            )
            .group_by(CustomerOrder.currency)
            .order_by(CustomerOrder.currency)
        )
        for currency, amount in orders.all():
            s.money("Purchase orders received in the week", amount, currency)
        s.count("Leads added in the week", await self._count(SalesLead, week.holds(SalesLead.created_at)))  # fmt: skip
        s.count(
            "Emails to customers in the week",
            await self._sent(OutreachMessage.sales_contact_id.is_not(None)),
        )
        s.count("Customer replies in the week", await self._replies(SalesActivity))
        worked = SalesLead.stage.not_in([LeadStage.CONVERTED, LeadStage.LOST, LeadStage.NURTURE])
        s.count(
            "Lead follow-ups due",
            await self._count(SalesLead, worked, SalesLead.next_follow_up_on <= today),
            alert=True,
        )
        for deal in deals:
            if deal.expected_close_on and deal.expected_close_on < today:
                s.item(
                    f"{deal.account.name}: {deal.name}",
                    f"Expected to close {deal.expected_close_on}, "
                    f"{_days(deal.expected_close_on, today)}",
                    f"#/sales/opportunities/{deal.id}",
                    alert=True,
                )
        for tender in (
            await self.session.scalars(
                select(Tender)
                .where(
                    Tender.state == TenderState.BIDDING,
                    Tender.closes_on.between(today, today + timedelta(days=21)),
                )
                .order_by(Tender.closes_on)
            )
        ).unique():
            s.item(
                f"Submit the bid: {tender.title}",
                f"{tender.buyer}, closes {_days(tender.closes_on, today)}",
                "#/sales/tenders",
                alert=tender.closes_on <= today + timedelta(days=7),
            )

    async def _customers(self, s: Section) -> None:
        today = self.week.today
        live = [OrderState.RECORDED, OrderState.CONFIRMED]
        late = (
            await self.session.scalars(
                select(CustomerOrder)
                .where(CustomerOrder.state.in_(live), CustomerOrder.deliver_by < today)
                .order_by(CustomerOrder.deliver_by)
            )
        ).unique().all()  # fmt: skip
        s.count("Orders past their delivery date", len(late), alert=True)
        for order in late:
            s.item(
                f"{order.account.name}: order {order.po_number}",
                f"Delivery {_days(order.deliver_by, today)}",
                "#/sales/orders",
                alert=True,
            )
        issues = await self.erp.rows(
            s,
            "Issue",
            ["subject", "status", "priority", "opening_date"],
            ["status", "not in", ["Resolved", "Closed"]],
        )
        if issues is not None:
            s.count("Open issues in ERPNext", len(issues), alert=True)
            for row in issues:
                s.item(
                    row["subject"] or row["name"],
                    f"{row['name']}, {row['status']}, opened {row['opening_date']}",
                    alert=row["priority"] == "High",
                )
        s.notes.append(
            "Warranty, service work and satisfaction ratings are not recorded yet, so they are not here"
        )

    # -- money -----------------------------------------------------------------

    async def _cash(self, s: Section) -> None:
        today = self.week.today
        held: dict[str, Decimal] = defaultdict(Decimal)
        balances = await self.erp.balances(s, today)
        for account, (amount, currency) in (balances or {}).items():
            held[currency] += amount
            s.money(f"In the ledger: {account}", amount, currency, alert=amount < 0)

        questions = (
            ("Sales Invoice", "customer", "Owed to us", "past its due date", 0),
            ("Purchase Invoice", "supplier", "We owe", "due within 14 days", 14),
        )
        for doctype, party, label, when, ahead in questions:
            rows = await self.erp.rows(
                s,
                doctype,
                [party, "due_date", "outstanding_amount", "party_account_currency"],
                ["docstatus", "=", 1],
                ["outstanding_amount", ">", 0],
            )
            if rows is None:
                continue
            edge = str(today + timedelta(days=ahead))
            total: dict[str, Decimal] = defaultdict(Decimal)
            pressing: dict[str, Decimal] = defaultdict(Decimal)
            for row in sorted(rows, key=lambda r: r["due_date"] or ""):
                amount, currency = _amount(row["outstanding_amount"]), row["party_account_currency"]
                total[currency] += amount
                due = row["due_date"]
                if due and (due <= edge if ahead else due < edge):
                    pressing[currency] += amount
                    s.item(
                        f"{label}: {row[party]}",
                        f"{row['name']}, {currency} {amount:,.2f}, "
                        f"{_days(date.fromisoformat(due), today)}",
                        _erp_link(doctype, row),
                        alert=due < str(today),
                    )
            for currency, amount in sorted(total.items()):
                s.money(label, amount, currency)
                # What we owe is pressing only if the money is not there.
                short = not ahead or (balances is not None and pressing[currency] > held[currency])
                s.money(
                    f"{label}, {when}",
                    pressing[currency],
                    currency,
                    alert=bool(pressing[currency]) and short,
                )
        await self._runway(s)

    async def _runway(self, s: Section) -> None:
        opening = self.settings.opening_cash
        service = FinancialService(self.session)
        # Burn does not depend on the opening balance. Cash and runway do.
        metrics = await service.latest_metrics(
            opening_cash=opening if opening is not None else Decimal(0), approved_only=True
        )
        if metrics is None:
            s.gap("No month of accounts has been approved, so there is no burn or runway")
            return
        currency = await self.session.scalar(
            select(FinancialPeriod.currency).where(
                FinancialPeriod.month == metrics.month,
                FinancialPeriod.basis == FinancialBasis.ACTUAL,
            )
        )
        s.text("Latest approved month", metrics.month)
        s.money("Average monthly burn, last 3 approved months", metrics.monthly_burn, currency)
        if opening is None:
            s.gap("Runway needs the cash held before the first recorded month (OPENING_CASH)")
        else:
            s.money("Cash in the approved accounts", metrics.cash, currency, alert=metrics.cash < 0)
            if metrics.cash_flow_positive:
                s.text("Runway", "Not burning cash")
            else:
                months = metrics.runway.quantize(Decimal("0.1"))
                s.text("Runway in months", months, alert=months < SHORT_RUNWAY)
                s.text("Cash runs out in", metrics.zero_cash)
        newest = self.week.start.strftime("%Y-%m")
        if metrics.month < newest:
            s.notes.append(
                f"Burn and runway stop at {metrics.month}; later months are not approved"
            )

    async def _spending(self, s: Section) -> None:
        """Bills, orders and budgets recorded here, and the look ahead from them."""
        week, today = self.week, self.week.today
        ahead = await outlook(self.session)
        for held in ahead["currencies"]:
            currency = held["currency"]
            s.money("Estimated cash today", Decimal(held["cash"]), currency,
                    alert=held["cash"].startswith("-"))  # fmt: skip
            months = held["runway_months"]
            if months:
                s.text(f"Estimated runway in months, {currency}", months,
                       alert=Decimal(months) < SHORT_RUNWAY)  # fmt: skip
                s.text(f"Estimated to run out in, {currency}", held["runs_out"])
            else:
                s.text(f"Estimated runway, {currency}", f"More than {held['horizon']} months")
            s.notes += [f"{currency}: {w}" for w in held["warnings"]]
        if not ahead["currencies"]:
            s.gap("Nobody has recorded a bank balance, so there is no estimate of runway")
        for currency in ahead["without_balance"]:
            s.gap(f"Costs in {currency} have no bank balance to come out of")
        s.notes.append(ahead["note"])

        paid = await self.session.execute(
            select(Bill.currency, func.sum(BillPayment.amount))
            .join(BillPayment, BillPayment.bill_id == Bill.id)
            .where(
                BillPayment.undone_at.is_(None), BillPayment.paid_on.between(week.start, week.end)
            )
            .group_by(Bill.currency)
        )
        for currency, amount in paid:
            s.money("Paid in the week", amount, currency)
        for bill in await bills_due(self.session, today + timedelta(days=14), _FINANCE):
            due = bill.due_on or bill.billed_on
            s.item(
                f"To pay: {bill.vendor}, {bill.number}",
                f"{bill.currency} {bill.amount - paid_on(bill):,.2f}, {_days(due, today)}",
                f"#/spending/bills/{bill.id}",
                alert=due < today,
            )
        for line, by in await over_budget(self.session):
            s.item(
                f"Over budget: {line.budget.name}, {line.category}",
                f"{line.budget.currency} {by:,.2f} more than agreed",
                f"#/spending/budgets/{line.budget_id}",
                alert=True,
            )

    async def _tax(self, s: Section) -> None:
        """What the bank and the tax papers still wait for."""
        lines, _ = await waiting(self.session)
        s.count("Bank lines nobody has explained", lines, alert=lines > 0)
        if await self.session.get(TaxProfile, 1) is None:
            s.gap(
                "The company's tax registrations are not filled in, so no tax papers are prepared"
            )
            return
        todo = await tax_summary(self.session)
        s.count("Bills without confirmed tax details", todo["bills_to_confirm"])
        s.count("On the GST portal without a bill", todo["portal"]["no_bill"], alert=True)
        s.count("Different on the GST portal", todo["portal"]["differs"], alert=True)
        month = self.week.today.strftime("%Y-%m")
        for period, tax in todo["tds_to_pay"].items():
            s.item(f"TDS of {period} to pay to the tax office", f"INR {tax:,.2f}", "#/tax/tds",
                   alert=period < month)  # fmt: skip
        for item in await unpaid_invoices(self.session):
            late = bool(item.due_on and item.due_on < self.week.today)
            due = _days(item.due_on, self.week.today) if item.due_on else "no due date"
            s.item(f"Owed by {item.customer}, {item.number}", f"INR {item.left:,.2f}, {due}",
                   "#/tax/invoices", alert=late)  # fmt: skip

    async def _documents(self, s: Section) -> None:
        """Only papers open to the whole company; the rest reach their owners directly."""
        today = self.week.today
        rows = await coming_up(self.session, None, today + timedelta(days=60))
        s.count("Dates in the next 60 days", len(rows))
        for item, day, what in rows:
            s.item(
                item.title,
                f"{what}, {day} ({_days(day, today)})",
                f"#/documents/{item.id}",
                alert=day <= today + timedelta(days=14),
            )
        s.notes.append("Confidential documents are left out. Their owners are reminded instead.")

    async def _milestones(self, s: Section) -> None:
        week, today = self.week, self.week.today
        done = await self.session.scalars(
            select(Milestone)
            .where(
                Milestone.state == MilestoneState.COMPLETED,
                Milestone.completed_on.between(week.start, week.end),
            )
            .order_by(Milestone.completed_on, Milestone.id)
        )
        done = list(done.unique())
        coming = await open_milestones(self.session, today + timedelta(days=30))
        s.count("Milestones finished in the week", len(done))
        s.count("Milestones late", sum(m.due_on < today for m in coming), alert=True)
        for m in done:
            s.item(f"Finished: {m.title}", f"{m.project.name}, accepted by {m.completed_by}",
                   f"#/projects/milestones/{m.id}")  # fmt: skip
        for m in coming:
            trouble = [p for p in problems(m) if not p.endswith("late")]
            s.item(
                f"{m.project.name}: {m.title}",
                f"Due {m.due_on} ({_days(m.due_on, today)})"
                + (f". {'. '.join(trouble)}" if trouble else ""),
                f"#/projects/milestones/{m.id}",
                alert=m.due_on < today or bool(trouble),
            )

    # -- operations, from ERPNext ----------------------------------------------

    async def _procurement(self, s: Section) -> None:
        today = self.week.today
        orders = await self.erp.rows(
            s,
            "Purchase Order",
            ["supplier", "schedule_date", "per_received", "docstatus"],
            ["docstatus", "<", 2],
            ["status", "not in", ["Completed", "Closed", "Cancelled"]],
        )
        if orders is not None:
            waiting = [r for r in orders if r["docstatus"] == 1 and r["per_received"] < 100]
            late = [r for r in waiting if r["schedule_date"] and r["schedule_date"] < str(today)]
            s.count("Purchase orders not fully received", len(waiting))
            s.count("Of those, late", len(late), alert=True)
            s.count("Purchase orders still in draft", sum(r["docstatus"] == 0 for r in orders))
            for row in sorted(late, key=lambda r: r["schedule_date"]):
                s.item(
                    f"{row['supplier']}: {row['name']}",
                    f"{row['per_received']:.0f}% received, "
                    f"{_days(date.fromisoformat(row['schedule_date']), today)}",
                    _erp_link("Purchase Order", row),
                    alert=True,
                )
        requests = await self.erp.rows(
            s,
            "Material Request",
            ["schedule_date", "status", "docstatus"],
            ["material_request_type", "=", "Purchase"],
            ["docstatus", "<", 2],
            ["status", "in", ["Draft", "Submitted", "Pending", "Partially Ordered"]],
        )
        if requests is not None:
            s.count("Purchase requests not yet ordered", len(requests))
            for row in sorted(requests, key=lambda r: r["schedule_date"] or ""):
                needed = row["schedule_date"]
                s.item(
                    f"Order what {row['name']} asks for",
                    f"{row['status']}, needed by {needed}",
                    _erp_link("Material Request", row),
                    alert=bool(needed) and needed <= str(today + timedelta(days=7)),
                )

    async def _inventory(self, s: Section) -> None:
        rows = await self.erp.rows(
            s,
            "Bin",
            ["item_code", "warehouse", "actual_qty", "projected_qty"],
            ["projected_qty", "<", 0],
            shared=True,
        )
        if rows is None:
            return
        s.count("Items short", len({r["item_code"] for r in rows}), alert=True)
        for row in sorted(rows, key=lambda r: r["projected_qty"]):
            s.item(
                row["item_code"],
                f"Short by {-row['projected_qty']:g} in {row['warehouse']}, "
                f"{row['actual_qty']:g} on the shelf",
                f"#/erp/Item/{row['item_code']}",
                alert=True,
            )
        s.notes.append("Short means that orders and reservations exceed stock and what is on order")

    async def _projects(self, s: Section) -> None:
        await self._milestones(s)
        week, today = self.week, self.week.today
        projects = await self.erp.rows(
            s,
            "Project",
            ["project_name", "percent_complete", "expected_end_date"],
            ["status", "=", "Open"],
        )
        if projects is not None:
            s.count("Open projects", len(projects))
            for row in sorted(projects, key=lambda r: r["expected_end_date"] or "9"):
                ends = row["expected_end_date"]
                due = f", due {ends} ({_days(date.fromisoformat(ends), today)})" if ends else ""
                s.item(
                    row["project_name"],
                    f"{row['percent_complete'] or 0:.0f}% complete{due or ', no end date'}",
                    _erp_link("Project", row),
                    alert=bool(ends) and ends < str(today),
                )
        late = await self.erp.rows(
            s,
            "Task",
            ["subject", "exp_end_date", "project"],
            ["status", "not in", ["Completed", "Cancelled", "Template"]],
            ["exp_end_date", "<", str(today)],
        )
        if late is not None:
            s.count("Project tasks overdue", len(late), alert=True)
            for row in sorted(late, key=lambda r: r["exp_end_date"]):
                s.item(
                    row["subject"],
                    f"{row['project'] or 'No project'}, "
                    f"{_days(date.fromisoformat(row['exp_end_date']), today)}",
                    _erp_link("Task", row),
                    alert=True,
                )
        s.count(
            "Platform tasks completed in the week",
            await self._count(WorkItem, week.holds(WorkItem.completed_at)),
        )

    async def _marketing(self, s: Section) -> None:
        week = self.week
        posted = list(
            await self.session.scalars(
                select(ContentOutput)
                .where(
                    ContentOutput.state == OutputState.PUBLISHED,
                    ContentOutput.published_on.between(week.start, week.end),
                )
                .order_by(ContentOutput.published_on, ContentOutput.id)
            )
        )
        s.count("Published in the week", len(posted))
        s.count(
            "Drafts not approved yet",
            await self._count(ContentOutput, ContentOutput.state == OutputState.DRAFT),
        )
        for row in posted:
            s.item(
                f"{CHANNELS[row.channel].label}: {row.title}",
                f"Published {row.published_on}",
                f"#/marketing/outputs/{row.id}",
            )
        for row, why in await due_to_publish(self.session, week.today + timedelta(days=7)):
            s.item(
                f"{row.title or row.run.topic}, planned {_days(row.planned_on, week.today)}",
                why,
                f"#/marketing/outputs/{row.id}",
                alert=row.planned_on < week.today,
            )
        latest = (
            select(ContentResult)
            .distinct(ContentResult.output_id)
            .where(ContentResult.on_date <= week.end)
            .order_by(ContentResult.output_id, ContentResult.on_date.desc())
            .subquery()
        )
        totals = (
            await self.session.execute(select(*(func.sum(latest.c[m]) for m in MEASURES)))
        ).one()
        for measure, total in zip(MEASURES, totals, strict=True):
            if total is not None:
                s.count(f"{measure.capitalize()} so far, all content", total)
        s.notes.append("Views, clicks and enquiries are typed in by people from each platform")

    async def _engineering(self, s: Section) -> None:
        drafts = await self.erp.rows(s, "BOM", ["item"], ["docstatus", "=", 0])
        if drafts is not None:
            s.count("Bills of materials not released", len(drafts))
            for row in drafts:
                s.item(f"{row['item']}: {row['name']}", "Draft", _erp_link("BOM", row))
        offered = (
            OpportunityStage.PILOT_PROPOSAL,
            OpportunityStage.COMMERCIAL_PROPOSAL,
            OpportunityStage.NEGOTIATION,
        )
        for deal in (
            await self.session.scalars(
                select(SalesOpportunity)
                .where(
                    SalesOpportunity.stage.in_(offered),
                    SalesOpportunity.feasibility != Feasibility.FEASIBLE,
                )
                .order_by(SalesOpportunity.id)
            )
        ).unique():
            s.item(
                f"{deal.account.name}: {deal.name}",
                f"At {_words(deal.stage)}, but technically {_words(deal.feasibility)}",
                f"#/sales/opportunities/{deal.id}",
                alert=deal.feasibility != Feasibility.FEASIBLE_WITH_WORK,
                needs="sales.read",
            )
        claims = await self._count(ProductClaim, ProductClaim.verified_at.is_(None))
        if claims:
            s.item(
                f"{claims} product claims are not verified",
                "They cannot be used in proposals until someone checks the evidence",
                "#/sales/products",
                needs="sales.read",
            )
        s.notes.append(
            "Engineering changes and test records are not kept in the platform yet, "
            "so risks from them are not here"
        )

    async def _production(self, s: Section) -> None:
        week, today = self.week, self.week.today
        orders = await self.erp.rows(
            s,
            "Work Order",
            ["production_item", "qty", "produced_qty", "status", "planned_end_date",
             "expected_delivery_date"],
            ["docstatus", "=", 1],
            ["status", "not in", ["Completed", "Closed", "Stopped", "Cancelled"]],
        )  # fmt: skip
        if orders is not None:
            s.count("Work orders open", len(orders))
            for row in orders:
                due = (row["expected_delivery_date"] or row["planned_end_date"] or "")[:10]
                s.item(
                    f"{row['production_item']}: {row['name']}",
                    f"{row['status']}, {row['produced_qty']:g} of {row['qty']:g} made"
                    + (f", {_days(date.fromisoformat(due), today)}" if due else ""),
                    _erp_link("Work Order", row),
                    alert=bool(due) and due < str(today),
                )
        done = await self.erp.rows(
            s,
            "Work Order",
            ["produced_qty"],
            ["status", "=", "Completed"],
            ["actual_end_date", "between", [str(week.start), str(week.end)]],
        )
        if done is not None:
            s.count("Work orders completed in the week", len(done))
        failed = await self.erp.rows(
            s,
            "Quality Inspection",
            ["item_code", "report_date"],
            ["docstatus", "=", 1],
            ["status", "=", "Rejected"],
            ["report_date", "between", [str(week.start), str(week.end)]],
        )
        if failed is not None:
            s.count("Inspections failed in the week", len(failed), alert=True)
            for row in failed:
                s.item(
                    f"Failed inspection: {row['item_code']}",
                    f"{row['name']}, {row['report_date']}",
                    _erp_link("Quality Inspection", row),
                    alert=True,
                )

    # -- people and compliance -------------------------------------------------

    async def _people(self, s: Section) -> None:
        open_ = WorkItem.state.not_in(CLOSED)
        late = WorkItem.due_at < self.week.now
        rows = (
            await self.session.execute(
                select(
                    User.full_name,
                    User.is_active,
                    func.count(),
                    func.count().filter(late),
                )
                .join(WorkItem, WorkItem.assignee_id == User.id)
                .where(open_)
                .group_by(User.id)
                .order_by(func.count().filter(late).desc(), func.count().desc(), User.full_name)
            )
        ).all()
        s.count("Open tasks", sum(r[2] for r in rows))
        s.count("Of those, overdue", sum(r[3] for r in rows), alert=True)
        s.count("Tasks with nobody assigned", await self._count(WorkItem, open_, WorkItem.assignee_id.is_(None)), alert=True)  # fmt: skip
        for name, active, count, overdue in rows:
            s.item(
                name + ("" if active else " (account suspended)"),
                f"{count} open tasks, {overdue} overdue",
                "#/inbox",
                alert=overdue or not active,
            )
        s.notes.append("Leave, attendance and hiring are not recorded in the platform yet")

    async def _compliance(self, s: Section) -> None:
        today = self.week.today
        items = (await self.session.scalars(select(Obligation).order_by(Obligation.id))).unique()
        late, soon, unsettled = [], [], 0
        for item in items:
            flags = attention(item, today)
            unsettled += item.applicability == Applicability.UNDETERMINED
            filing = current_filing(item)
            dates = [
                (on, label)
                for on, label, wanted in (
                    (filing.due_on if filing else None, "due", {"overdue", "due_soon"}),
                    (item.renews_on, "renews", {"expired", "renewal_due"}),
                )
                if on and wanted & set(flags)
            ]
            for on, label in dates:
                (late if on < today else soon).append((on, label, item))
        s.count("Overdue or expired", len(late), alert=True)
        s.count("Coming up", len(soon))
        s.count("Not yet known whether they apply", unsettled)
        for on, label, item in sorted(late + soon, key=lambda x: x[0]):
            owner = item.owner.full_name if item.owner else "nobody responsible"
            s.item(
                item.requirement,
                f"{label.capitalize()} {on} ({_days(on, today)}), {owner}",
                f"#/compliance/items/{item.id}",
                alert=on < today or item.owner is None,
            )
        if not late and not soon:
            s.notes.append("Only what people have entered in the register can appear here")
