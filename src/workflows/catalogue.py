"""What a rule can listen to, and the ready recipes.

Events come from the audit log, so whatever a person or a job does through the
services can start a rule. Task events are left out: a rule could otherwise
start itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.compliance.models import Filing, FilingState
from src.config.constants import MeetingStatus
from src.core.enums import WorkPriority, WorkState
from src.core.models import WorkItem
from src.database.models import (
    Commitment,
    DiligenceRequest,
    FundraisingRound,
    InvestorMeeting,
    InvestorTarget,
)
from src.documents.models import CompanyDocument, DocumentAccess, DocumentState
from src.grants.models import GrantApplication, GrantMilestone, GrantState
from src.marketing.models import ContentOutput, OutputState
from src.outreach.models import Campaign
from src.projects.models import Milestone, MilestoneState
from src.reports.models import WeeklyReport
from src.sales.enums import DocumentState as QuoteState, OrderState, TenderState
from src.sales.models import CustomerOrder, SalesDocument, SalesLead, SalesOpportunity, Tender
from src.spending.models import Bill, BillState, Purchase, PurchaseState
from src.tax.models import SalesInvoice, TaxPaper

MODULES = {
    "fundraising": "Fundraising, investors and data room",
    "grants": "Grants",
    "sales": "B2B leads, sales and quotations",
    "campaigns": "Email campaigns",
    "marketing": "Marketing content",
    "spending": "Spending, budgets and runway",
    "projects": "Prototype milestones",
    "documents": "Company documents",
    "compliance": "Compliance register",
    "meetings": "Meetings, tasks and approvals",
    "reports": "Weekly report",
    "tax": "Banking, GST and TDS",
}


@dataclass(frozen=True)
class Fact:
    """Something a condition can look at."""

    label: str
    kind: str  # number, text or choice
    read: Callable[[Any, dict], Any]
    choices: tuple[str, ...] = ()


def number(label: str, name: str) -> Fact:
    return Fact(label, "number", lambda r, _: getattr(r, name))


def text(label: str, name: str) -> Fact:
    return Fact(label, "text", lambda r, _: getattr(r, name))


def choice(label: str, name: str, values: Any) -> Fact:
    return Fact(label, "choice", lambda r, _: getattr(r, name), tuple(v.value for v in values))


def moved_to(label: str, name: str, values: Any) -> Fact:
    """Where the event moved it, which may not be where it is by now."""
    names = tuple(v.value for v in values)
    return Fact(label, "choice", lambda r, c: (c.get(name) or {}).get("to"), names)


@dataclass(frozen=True)
class Trigger:
    key: str
    module: str
    label: str
    #: Who may know about such records.
    needs: str
    model: type
    link: str
    title: Callable[[Any], str]
    #: The audit action and entity type, for something that happens.
    event: tuple[str, str] | None = None
    #: The column with the date, for something that comes up.
    day: str | None = None
    where: Callable[[], list[Any]] = list
    facts: dict[str, Fact] = field(default_factory=dict)
    #: The user id, or the email, of who looks after it.
    owner: Callable[[Any], int | str | None] = lambda r: r.owner_id
    hidden: Callable[[Any], bool] = lambda r: False


def _private(record: Any) -> bool:
    """Salaries and the like: known to finance only."""
    line = record.budget_line
    return bool(line and line.budget.confidential) or bool(getattr(record, "recurring_id", None))


def _stages(model: type, column: str) -> Any:
    return model.__table__.c[column].type.enums


def _named(values: Any) -> tuple[Any, ...]:
    return tuple(type("Choice", (), {"value": v}) for v in values)


_MONEY = {"amount": number("Amount", "amount"), "currency": text("Currency", "currency")}
_GRANT = {
    "amount": number("Amount awarded", "amount_awarded"),
    "asked": number("Amount asked for", "amount_requested"),
    "funder": text("Funder", "funder"),
}
_DEAL = {
    "value": number("Expected value", "expected_value"),
    "currency": text("Currency", "currency"),
}
_BILL = _MONEY | {"vendor": text("Vendor", "vendor")}
_PURCHASE = {
    "amount": number("Total", "total"),
    "vendor": text("Vendor", "vendor"),
    "currency": text("Currency", "currency"),
}
_PAPER = {"kind": choice("Kind", "kind", _named(_stages(CompanyDocument, "kind"))),
          "party": text("Other party", "party")}  # fmt: skip
_BID = {"value": number("Estimated value", "estimated_value"), "buyer": text("Buyer", "buyer")}
_ORDER = _MONEY


def _open(column: Any, *states: Any) -> Callable[[], list[Any]]:
    return lambda: [column.in_(states)]


def _grant(key: str, label: str, action: str, **more: Any) -> Trigger:
    return Trigger(
        key, "grants", label, "fundraising.read", GrantApplication,
        "#/grants/applications/{id}", lambda r: r.programme, (action, "grant_application"),
        facts=_GRANT, **more,
    )  # fmt: skip


def _milestone(key: str, label: str, **more: Any) -> Trigger:
    return Trigger(
        key, "projects", label, "projects.read", Milestone, "#/projects/milestones/{id}",
        lambda r: f"{r.project.name}: {r.title}",
        facts={"project": Fact("Project", "text", lambda r, _: r.project.name),
               "title": text("Milestone", "title")},
        **more,
    )  # fmt: skip


def _paper(key: str, label: str, **more: Any) -> Trigger:
    return Trigger(
        key, "documents", label, "documents.read", CompanyDocument, "#/documents/{id}",
        lambda r: r.title, facts=_PAPER,
        hidden=lambda r: r.access != DocumentAccess.COMPANY, **more,
    )  # fmt: skip


TRIGGERS: dict[str, Trigger] = {
    t.key: t
    for t in (
        # Fundraising
        Trigger("round.status", "fundraising", "A funding round changes status",
                "fundraising.read", FundraisingRound, "#/fundraising/rounds/{id}",
                lambda r: r.name, ("round.status", "fundraising_round"),
                facts={"to": moved_to("New status", "status", _named(
                    ("planning", "active", "paused", "closed")))},
                owner=lambda r: None),
        Trigger("target.stage", "fundraising", "An investor moves to another stage",
                "fundraising.read", InvestorTarget, "#/fundraising/targets/{id}",
                lambda r: f"investor {r.id}", ("target.stage", "investor_target"),
                facts={"to": moved_to("New stage", "stage", _named(
                    _stages(InvestorTarget, "stage")))}),
        Trigger("commitment.signed", "fundraising", "An investment is signed", "fundraising.read",
                Commitment, "#/fundraising", lambda r: r.investor_name,
                ("commitment.signed", "commitment"), facts=_MONEY, owner=lambda r: None),
        Trigger("diligence.requested", "fundraising", "An investor asks for a paper",
                "fundraising.read", DiligenceRequest, "#/fundraising/targets/{target_id}",
                lambda r: r.item, ("diligence.requested", "diligence_request"),
                owner=lambda r: None),
        # Grants
        _grant("grant.started", "A grant application is started", "grant.started"),
        _grant("grant.submitted", "A grant application is submitted", "grant.submitted"),
        _grant("grant.awarded", "A grant is awarded", "grant.awarded"),
        _grant("grant.rejected", "A grant is refused", "grant.rejected"),
        Trigger("grant.closes", "grants", "A grant's closing date", "fundraising.read",
                GrantApplication, "#/grants/applications/{id}", lambda r: r.programme,
                day="closes_on", facts=_GRANT,
                where=_open(GrantApplication.state, GrantState.PREPARING,
                            GrantState.PENDING_APPROVAL)),
        Trigger("grant.milestone", "grants", "The date of a grant's milestone",
                "fundraising.read", GrantMilestone, "#/grants/applications/{application_id}",
                lambda r: r.title, day="due_on", owner=lambda r: None,
                facts={"amount": number("Instalment", "amount")},
                where=lambda: [GrantMilestone.completed_on.is_(None)]),
        # Sales
        Trigger("lead.created", "sales", "A lead is added", "sales.read", SalesLead,
                "#/sales/leads/{id}", lambda r: r.title, ("lead.created", "sales_lead"),
                facts={"value": number("Estimated value", "estimated_value"),
                       "country": Fact("Country", "text", lambda r, _: r.account.country)}),
        Trigger("lead.stage", "sales", "A lead moves to another stage", "sales.read", SalesLead,
                "#/sales/leads/{id}", lambda r: r.title, ("lead.stage", "sales_lead"),
                facts={"to": moved_to("New stage", "stage", _named(_stages(SalesLead, "stage"))),
                       "score": number("Score", "score")}),
        Trigger("opportunity.stage", "sales", "A deal moves to another stage", "sales.read",
                SalesOpportunity, "#/sales/opportunities/{id}", lambda r: r.name,
                ("opportunity.stage", "sales_opportunity"),
                facts=_DEAL | {"to": moved_to("New stage", "stage", _named(
                    _stages(SalesOpportunity, "stage")))}),
        Trigger("quotation.accepted", "sales", "A customer accepts a quotation", "sales.read",
                SalesDocument, "#/sales/opportunities/{opportunity_id}", lambda r: r.number,
                ("document.accepted", "sales_document"),
                facts={"amount": number("Total", "grand_total")},
                owner=lambda r: r.opportunity.owner_id),
        Trigger("quotation.expires", "sales", "The last day of a quotation", "sales.read",
                SalesDocument, "#/sales/opportunities/{opportunity_id}", lambda r: r.number,
                day="valid_until", facts={"amount": number("Total", "grand_total")},
                where=_open(SalesDocument.state, QuoteState.ISSUED),
                owner=lambda r: r.opportunity.owner_id),
        Trigger("order.recorded", "sales", "A purchase order arrives", "sales.read",
                CustomerOrder, "#/sales/orders", lambda r: f"order {r.po_number}",
                ("order.recorded", "customer_order"), facts=_ORDER, owner=lambda r: None),
        Trigger("order.state", "sales", "An order changes state", "sales.read", CustomerOrder,
                "#/sales/orders", lambda r: f"order {r.po_number}",
                ("order.state", "customer_order"), owner=lambda r: None,
                facts=_ORDER | {"to": moved_to("New state", "state", OrderState)}),
        Trigger("order.delivery", "sales", "The delivery date of an order", "sales.read",
                CustomerOrder, "#/sales/orders", lambda r: f"order {r.po_number}",
                day="deliver_by", facts=_ORDER, owner=lambda r: None,
                where=_open(CustomerOrder.state, OrderState.RECORDED, OrderState.CONFIRMED)),
        Trigger("tender.closes", "sales", "The closing date of a tender", "sales.read", Tender,
                "#/sales/tenders", lambda r: r.title, day="closes_on", facts=_BID,
                owner=lambda r: None,
                where=_open(Tender.state, TenderState.IDENTIFIED, TenderState.ASSESSED,
                            TenderState.BIDDING)),
        # Campaigns
        Trigger("campaign.paused", "campaigns", "A campaign is paused", "sales.read", Campaign,
                "#/campaigns/{id}", lambda r: r.name, ("campaign.paused", "campaign"),
                facts={"audience": choice("Written to", "audience", _named(
                    _stages(Campaign, "audience")))},
                owner=lambda r: r.created_by),
        Trigger("campaign.finished", "campaigns", "A campaign finishes", "sales.read", Campaign,
                "#/campaigns/{id}", lambda r: r.name, ("campaign.finished", "campaign"),
                facts={"audience": choice("Written to", "audience", _named(
                    _stages(Campaign, "audience")))},
                owner=lambda r: r.created_by),
        # Marketing
        Trigger("content.published", "marketing", "Content goes online", "marketing.read",
                ContentOutput, "#/marketing/outputs/{id}", lambda r: r.title or r.run.topic,
                ("content.published", "content_output"), facts={"channel": text("Channel",
                "channel")}, owner=lambda r: r.published_by),
        Trigger("content.planned", "marketing", "The planned day of content", "marketing.read",
                ContentOutput, "#/marketing/outputs/{id}", lambda r: r.title or r.run.topic,
                day="planned_on", facts={"channel": text("Channel", "channel")},
                where=lambda: [ContentOutput.state.in_([OutputState.PENDING, OutputState.FAILED,
                                                        OutputState.DRAFT])],
                owner=lambda r: r.run.created_by),
        # Spending
        Trigger("purchase.ordered", "spending", "Something is ordered", "spending.read", Purchase,
                "#/spending/purchases/{id}", lambda r: r.title, ("purchase.ordered", "purchase"),
                facts=_PURCHASE, owner=lambda r: r.requested_by, hidden=_private),
        Trigger("purchase.received", "spending", "An order arrives", "spending.read", Purchase,
                "#/spending/purchases/{id}", lambda r: r.title, ("purchase.received", "purchase"),
                facts=_PURCHASE, owner=lambda r: r.requested_by, hidden=_private),
        Trigger("purchase.needed", "spending", "The day a purchase is needed", "spending.read",
                Purchase, "#/spending/purchases/{id}", lambda r: r.title, day="needed_by",
                facts=_PURCHASE, owner=lambda r: r.requested_by, hidden=_private,
                where=_open(Purchase.state, PurchaseState.DRAFT, PurchaseState.PENDING_APPROVAL,
                            PurchaseState.ORDERED)),
        Trigger("bill.added", "spending", "A bill is entered", "spending.read", Bill,
                "#/spending/bills/{id}", lambda r: f"{r.vendor}, {r.number}",
                ("bill.added", "bill"), facts=_BILL, owner=lambda r: r.recorded_by,
                hidden=_private),
        Trigger("bill.due", "spending", "The due date of a bill", "spending.read", Bill,
                "#/spending/bills/{id}", lambda r: f"{r.vendor}, {r.number}", day="due_on",
                facts=_BILL, owner=lambda r: r.recorded_by, hidden=_private,
                where=_open(Bill.state, BillState.RECORDED, BillState.APPROVED)),
        # Milestones
        _milestone("milestone.completed", "A milestone is finished",
                   event=("milestone.completed", "milestone")),
        _milestone("milestone.due", "The date of a milestone", day="due_on",
                   where=_open(Milestone.state, MilestoneState.PLANNED,
                               MilestoneState.IN_PROGRESS)),
        # Documents
        _paper("document.signed", "A company paper is signed",
               event=("document.signed", "company_document")),
        _paper("document.expires", "The end of a company paper", day="expires_on",
               where=_open(CompanyDocument.state, DocumentState.IN_FORCE)),
        # Compliance
        Trigger("filing.due", "compliance", "The due date of a filing", "compliance.write", Filing,
                "#/compliance/items/{obligation_id}", lambda r: r.obligation.requirement,
                day="due_on",
                where=_open(Filing.state, FilingState.OPEN, FilingState.PREPARED),
                facts={"category": Fact("Category", "text",
                                        lambda r, _: r.obligation.category.value)},
                owner=lambda r: r.obligation.owner_id),
        Trigger("filing.completed", "compliance", "A filing is completed", "compliance.write",
                Filing, "#/compliance/items/{obligation_id}", lambda r: r.obligation.requirement,
                ("compliance.completed", "filing"), owner=lambda r: r.obligation.owner_id,
                facts={"category": Fact("Category", "text",
                                        lambda r, _: r.obligation.category.value)}),
        # Meetings
        Trigger("meeting.customer", "meetings", "A customer meeting ends", "sales.read",
                InvestorMeeting, "#/meetings/{id}", lambda r: r.title,
                ("meeting.closed", "investor_meeting"), owner=lambda r: None,
                hidden=lambda r: not r.account_id or r.status == MeetingStatus.CANCELLED),
        Trigger("meeting.investor", "meetings", "An investor meeting ends", "fundraising.read",
                InvestorMeeting, "#/meetings/{id}", lambda r: r.title,
                ("meeting.closed", "investor_meeting"), owner=lambda r: None,
                hidden=lambda r: bool(r.account_id) or r.status == MeetingStatus.CANCELLED),
        Trigger("task.moved", "meetings", "A task moves to another state", "reports.write",
                WorkItem, "#/tasks/{id}", lambda r: r.title, ("task.updated", "task"),
                facts={"to": moved_to("New state", "state", WorkState),
                       "priority": choice("Priority", "priority", WorkPriority),
                       "label": Fact("Label", "text", lambda r, _: ", ".join(r.labels or ()))},
                owner=lambda r: r.assignee_id,
                # A rule never answers its own tasks, so rules cannot feed each other.
                hidden=lambda r: r.is_private or r.kind in ("workflow", "document")),
        # Weekly report
        Trigger("report.prepared", "reports", "The weekly report is ready", "reports.read",
                WeeklyReport, "#/weekly/{id}", lambda r: f"the week of {r.week_start}",
                ("weekly_report.prepared", "weekly_report"), owner=lambda r: None),
        # Tax
        Trigger("paper.closed", "tax", "A tax month is closed", "tax.read", TaxPaper,
                "#/tax/papers/{id}", lambda r: f"{r.kind.value.upper()} of {r.period}",
                ("tax_paper.closed", "tax_paper"), owner=lambda r: None,
                facts={"kind": choice("Tax", "kind", _named(("gst", "tds")))}),
        Trigger("invoice.due", "tax", "The day a customer should have paid", "tax.read",
                SalesInvoice, "#/tax/invoices", lambda r: f"{r.customer}, {r.number}",
                day="due_on", owner=lambda r: None, facts={"customer": text("Customer",
                "customer")}, where=lambda: [SalesInvoice.state == "issued"],
                hidden=lambda r: not r.left),
    )
}  # fmt: skip


def step(title: str, after: int = 0, done_when: str | None = None) -> dict[str, Any]:
    return {"title": title, "after_days": after, "done_when": done_when}


def _if(field_: str, op: str, value: Any) -> dict[str, Any]:
    return {"field": field_, "op": op, "value": value}


@dataclass(frozen=True)
class Recipe:
    key: str
    name: str
    why: str
    trigger: str
    steps: tuple[dict[str, Any], ...]
    conditions: tuple[dict[str, Any], ...] = ()
    days: int = 0
    tell: bool = False


RECIPES: dict[str, Recipe] = {
    r.key: r
    for r in (
        Recipe("round-opens", "Get ready when a round opens",
               "The first week of a round decides how fast it moves.", "round.status", (
                   step("Check that the pitch deck in the data room is the latest one", 1),
                   step("Check each claim in the deck against its evidence", 2),
                   step("Put the approved accounts and the cap table in the data room", 3),
                   step("Rank the investors and choose the first twenty", 3)),
               (_if("to", "is", "active"),)),
        Recipe("diligence-starts", "Prepare for diligence",
               "An investor who begins checks asks for the same papers every time.",
               "target.stage", (
                   step("Collect incorporation papers and shareholder records", 2),
                   step("Collect founder, employment and IP assignment agreements", 3),
                   step("Collect approved accounts, tax papers and the budget", 3),
                   step("Agree who answers questions, and by when", 1)),
               (_if("to", "is", "diligence"),)),
        Recipe("investment-signed", "After an investment is signed",
               "Money and share papers have legal dates.", "commitment.signed", (
                   step("Ask the company secretary for the filings this investment needs", 1),
                   step("File the signed agreement under company documents", 1),
                   step("Watch the bank for the money and record it when it arrives", 7))),
        Recipe("grant-begins", "Plan a grant application",
               "Most refused applications miss a paper or a signature.", "grant.started", (
                   step("Read the guidelines and list every paper asked for", 1),
                   step("Confirm eligibility with the funder where it is unclear", 2),
                   step("Agree the budget with finance", 4),
                   step("Ask partners and referees for their letters", 4))),
        Recipe("grant-awarded", "Set up an awarded grant",
               "Funders ask for separate records from the first day.", "grant.awarded", (
                   step("File the signed grant agreement", 2),
                   step("Enter the grant's milestones and instalments", 3),
                   step("Link the prototype project and its budget to the grant", 3),
                   step("Ask the bank whether the grant needs an account of its own", 5),
                   step("Tell everyone who spends which costs the grant allows", 5)), tell=True),
        Recipe("grant-refused", "Learn from a refused grant",
               "The reasons help the next application.", "grant.rejected", (
                   step("Ask the funder for the reviewers' comments", 3),
                   step("Write down what to change, and whether to apply again", 10))),
        Recipe("grant-report", "Report on a grant milestone in time",
               "A late report holds back the next instalment.", "grant.milestone", (
                   step("Collect the proof for this grant milestone", 0),
                   step("Send finance the utilisation statement to check", 5)), days=-21),
        Recipe("new-lead", "Answer a new lead quickly",
               "A lead that waits a week is often gone.", "lead.created", (
                   step("Read about the company and rate the lead", 1),
                   step("Find the person who decides", 2))),
        Recipe("deal-won", "Hand a won deal over", "The work starts when the sale ends.",
               "opportunity.stage", (
                   step("Read the agreed scope with those who will deliver it", 2),
                   step("Agree dates with the customer in writing", 3),
                   step("Ask finance to raise the advance invoice in the accounts", 3),
                   step("List the site permissions and insurance this job needs", 5)),
               (_if("to", "is", "won"),)),
        Recipe("deal-lost", "Learn from a lost deal", "Patterns only show when they are kept.",
               "opportunity.stage", (step("Ask the customer what decided it, and note it", 5),),
               (_if("to", "is", "lost"),)),
        Recipe("quotation-ends", "Before a quotation runs out",
               "The last week is a natural moment to ask.", "quotation.expires", (
                   step("Ask the customer for a decision, or offer a new date", 0),), days=-7),
        Recipe("order-late", "Before a delivery date", "Customers forgive news, not silence.",
               "order.delivery", (
                   step("Confirm the delivery date with the customer, or agree another", 0),),
               days=-10),
        Recipe("tender-closes", "Finish a tender in time",
               "Portals are slow on the last day.", "tender.closes", (
                   step("Decide whether to bid", 0),
                   step("Check the deposit, the fee and the signing certificate", 2),
                   step("Submit on the portal yourself, two days early", 12)), days=-14),
        Recipe("campaign-stops", "Look at a paused campaign",
               "It usually pauses for bounces or complaints.", "campaign.paused", (
                   step("Find out why it paused, and clean the addresses", 1),)),
        Recipe("campaign-ends", "Use what a campaign taught", "Replies are worth more than sends.",
               "campaign.finished", (
                   step("Follow up everyone who answered with interest", 1),
                   step("Note which subject and first line worked", 3))),
        Recipe("content-results", "Measure what was published",
               "Results steer the next topics.", "content.published", (
                   step("Answer the comments", 2),
                   step("Enter the views, clicks and enquiries", 7))),
        Recipe("content-late", "Content that is not ready",
               "Three days is enough to finish and approve it.", "content.planned", (
                   step("Finish this and send it for approval", 0),), days=-3),
        Recipe("goods-arrive", "When an order arrives", "Problems found late are paid for.",
               "purchase.received", (
                   step("Check the goods against the order, and note what is wrong", 1),
                   step("Ask the vendor for the bill if it did not come", 3))),
        Recipe("large-bill", "Look twice at a large bill", "Mistakes cost most here.",
               "bill.added", (
                   step("Compare this bill with its order and the goods received", 1),
                   step("Confirm the vendor's bank details by a phone call you make", 2)),
               (_if("amount", "at_least", "100000"),)),
        Recipe("milestone-done", "Use a finished milestone",
               "Proof of progress helps every other part of the company.",
               "milestone.completed", (
                   step("Decide what investors may be told about this milestone", 2),
                   step("Decide whether it is worth an announcement, and whether it gives away "
                        "anything patentable", 3),
                   step("Compare what it cost with the plan", 5))),
        Recipe("milestone-near", "Two weeks before a milestone",
               "There is still time to change the plan.", "milestone.due", (
                   step("Check whether this date still holds, and say so if it does not", 0),),
               days=-14),
        Recipe("contract-signed", "After a contract is signed",
               "Promises in contracts are easy to forget.", "document.signed", (
                   step("Enter its end and notice dates, and what the company must do", 2),),
               (_if("kind", "is", "contract"),)),
        Recipe("insurance-ends", "Renew insurance and licences in time",
               "Work may have to stop without them.", "document.expires", (
                   step("Ask for renewal quotes or start the renewal", 0),
                   step("File the renewed paper", 30)), days=-45),
        Recipe("filing-near", "Collect papers before a filing",
               "Professionals need time to check.", "filing.due", (
                   step("Collect the figures and send them to the reviewer", 0),), days=-10),
        Recipe("customer-met", "After a customer meeting", "Within a day is best.",
               "meeting.customer", (
                   step("Write to the customer with what was agreed", 1),
                   step("Update the requirements and the expected value", 1))),
        Recipe("investor-met", "After an investor meeting", "Within a day is best.",
               "meeting.investor", (
                   step("Write to the investor with thanks and the answers promised", 1),
                   step("Note the objections, and what would settle them", 2))),
        Recipe("weekly-review", "Review the week together", "Decisions wait for a conversation.",
               "report.prepared", (step("Read the report and agree the week's decisions", 1),)),
        Recipe("tax-month", "After a tax month is closed", "Closing a month here files nothing.",
               "paper.closed", (
                   step("Check with the accountant that the return is filed and paid", 3),
                   step("File the acknowledgement in the compliance register", 5))),
        Recipe("customer-late", "When a customer pays late", "Ask politely and early.",
               "invoice.due", (step("Ask the customer when they will pay", 0),), days=5),
    )
}  # fmt: skip
