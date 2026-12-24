"""What each paper says. Every figure is read from a record, none is estimated."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.compliance.models import Applicability, Obligation
from src.compliance.service import attention, current_filing, today
from src.config.constants import RoundStatus
from src.config.settings import Settings
from src.database.models import FundraisingRound
from src.database.types import utcnow
from src.grants.models import GrantApplication
from src.investors.models import DataRoomFile, FileAccess
from src.marketing.channels import CHANNELS
from src.marketing.models import ContentOutput, ContentResult, OutputState
from src.projects.service import awarded_grants, for_investors
from src.reports.sections import Builder, Week, open_erp
from src.sales.outreach import verified_claims
from src.spending.models import Bill, BillState

ZERO = Decimal(0)


@dataclass
class Text:
    """One paper, before it is kept."""

    title: str
    subject: str = ""
    link: str | None = None
    lines: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)

    def head(self, text: str) -> None:
        self.lines += ["", f"## {text}", ""]

    def say(self, *lines: str) -> None:
        self.lines += lines

    def points(self, items: list[str], none: str) -> None:
        self.lines += [f"- {i}" for i in items] or [none]

    def table(self, head: list[str], rows: list[list[Any]], none: str) -> None:
        if not rows:
            self.lines.append(none)
            return
        cells = [head, ["---"] * len(head), *rows]
        # A bar inside a value would start a new column.
        self.lines += [
            "| " + " | ".join(str(c if c is not None else "").replace("|", "/") for c in r) + " |"
            for r in cells
        ]

    @property
    def body(self) -> str:
        return "\n".join([f"# {self.title}", *self.lines]).strip() + "\n"


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    @property
    def name(self) -> str:
        return f"{self.start:%B %Y}"


@dataclass
class Desk:
    session: AsyncSession
    settings: Settings
    period: Period


def _money(value: Decimal, currency: str) -> str:
    return f"{currency} {value:,.2f}"


# -- fundraising -----------------------------------------------------------------------


async def investor_update(d: Desk) -> AsyncIterator[Text]:
    """Only wording cleared for investors goes in. Money raised is left out on purpose."""
    round_ = await d.session.scalar(
        select(FundraisingRound)
        .where(FundraisingRound.status == RoundStatus.ACTIVE)
        .order_by(FundraisingRound.id)
        .limit(1)
    )
    if round_ is None:
        return
    p = Text(f"{d.settings.company_name}: update for {d.period.name}", link="#/fundraising")
    done = [
        m
        for m in await for_investors(d.session)
        if d.period.start <= m.completed_on <= d.period.end
    ]
    p.head("What we finished")
    p.points([m.investor_note for m in done], "[Write: what was finished this month]")
    if not done:
        p.gaps.append("No milestone finished this month has wording cleared for investors. Clear "
                      "it on the milestone's page.")  # fmt: skip
    p.head("What we can show")
    p.points(await verified_claims(d.session), "[Write: what has been tested and verified]")
    p.head("What did not go as planned")
    p.say("[Write: say it plainly, and what changes because of it]")
    p.head("What comes next")
    p.say("[Write: the next steps, as plans and not as promises]")
    p.head("Where you could help")
    p.say("[Write: one specific request]")
    p.gaps += [
        "Money raised, interest from other investors, cash and runway are not in the text. Add "
        "only what the founders agree to say.",
        "Sending it needs an approval, like every message to investors.",
    ]
    yield p


#: What investors usually ask for. A guide to check against, not a rule.
ROOM = {
    "Business": ("Pitch deck", ("deck", "pitch", "presentation")),
    "Financial": ("Financial plan and approved accounts", ("financ", "account", "projection",
                                                         "budget", "balance")),
    "Legal": ("Certificate of incorporation, articles and share register",
              ("incorporat", "articles", "memorandum", "moa", "aoa", "share", "cap table")),
    "Product": ("What the prototype does, with test results", ("product", "prototype", "test",
                                                              "technical", "demo")),
    "Team": ("Founders and team", ("team", "founder", "cv", "resume", "organi")),
    "Market": ("Market and competitors", ("market", "competit", "customer")),
}  # fmt: skip
STALE = timedelta(days=180)


async def data_room_check(d: Desk) -> AsyncIterator[Text]:
    rounds = await d.session.scalar(
        select(FundraisingRound.id).where(FundraisingRound.status == RoundStatus.ACTIVE).limit(1)
    )
    files = list(
        await d.session.scalars(
            select(DataRoomFile)
            .where(DataRoomFile.withdrawn_at.is_(None))
            .order_by(DataRoomFile.category, DataRoomFile.title)
        )
    )
    if rounds is None and not files:
        return
    p = Text(f"Data room check, {d.period.name}", link="#/fundraising/data_room")
    rows = []
    for area, (what, words) in ROOM.items():
        own = [f for f in files if f.category.casefold() == area.casefold()]
        fits = [f for f in own if any(w in f.title.casefold() for w in words)]
        cleared = [f for f in fits if f.access == FileAccess.INVESTORS]
        state = (
            "Cleared for investors" if cleared
            else "There, not cleared" if fits
            else "Something is there; check that it fits" if own
            else "Missing"
        )  # fmt: skip
        rows.append([area, what, state, ", ".join(f.title for f in fits or own)])
        if not own:
            p.gaps.append(f"{area}: nothing yet. Investors usually ask for: {what.lower()}.")
    p.head("What investors usually ask for")
    p.table(["Area", "Usually asked for", "State", "Files"], rows, "")
    old = [f for f in files if utcnow() - f.updated_at > STALE]
    p.head("Not changed for six months")
    p.points([f"{f.title} ({f.updated_at:%d %b %Y})" for f in old], "None.")
    p.say("", "This compares titles and areas. It does not read the files or judge them.")
    yield p


# -- grants ----------------------------------------------------------------------------


async def grant_use(d: Desk) -> AsyncIterator[Text]:
    """How the money of each grant was used, up to the end of the month."""
    ends = d.period.end
    for g in await awarded_grants(d.session):
        g = await d.session.scalar(
            select(GrantApplication)
            .where(GrantApplication.id == g.id)
            .options(
                selectinload(GrantApplication.budget),
                selectinload(GrantApplication.milestones),
                selectinload(GrantApplication.expenses),
            )
        )
        p = Text(f"Use of funds: {g.programme}, up to {ends:%d %b %Y}", subject=str(g.id),
                 link=f"#/grants/applications/{g.id}")  # fmt: skip
        spent = [e for e in g.expenses if e.spent_on <= ends]
        got = sum((m.received_amount or ZERO for m in g.milestones
                   if m.received_on and m.received_on <= ends), ZERO)  # fmt: skip
        used = sum((e.amount for e in spent), ZERO)
        p.head("Summary")
        p.table(
            ["", "Amount"],
            [
                ["Sanctioned", _money(g.amount_awarded, g.currency) if g.amount_awarded
                 else "[Write: the sanctioned amount]"],
                ["Received", _money(got, g.currency)],
                ["Used", _money(used, g.currency)],
                ["Received and not used yet", _money(got - used, g.currency)],
            ],
            "",
        )  # fmt: skip
        p.head("By budget head")
        rows = []
        for line in g.budget:
            gone = sum((e.amount for e in spent if e.budget_line_id == line.id), ZERO)
            rows.append(
                [
                    line.category,
                    *(_money(x, g.currency) for x in (line.amount, gone, line.amount - gone)),
                ]
            )
            if gone > line.amount:
                p.gaps.append(f"{line.category} is over its sanctioned amount. Moving money "
                              "between heads may need the funder's consent.")  # fmt: skip
        p.table(["Head", "Sanctioned", "Used", "Left"], rows, "[No budget heads are recorded.]")
        p.head("Expenses")
        heads = {line.id: line.category for line in g.budget}
        p.table(
            ["Date", "Head", "Document", "Amount"],
            [[e.spent_on, heads.get(e.budget_line_id), e.document, _money(e.amount, g.currency)]
             for e in sorted(spent, key=lambda e: (e.spent_on, e.id))],
            "Nothing was charged to this grant yet.",
        )  # fmt: skip
        p.head("What was promised")
        p.table(
            ["Milestone", "Due", "Completed", "Evidence"],
            [[m.title, m.due_on, m.completed_on or "Not yet", m.completion_evidence]
             for m in sorted(g.milestones, key=lambda m: (m.due_on, m.id))],
            "[No milestones are recorded.]",
        )  # fmt: skip
        for bill in (
            await d.session.scalars(
                select(Bill).where(Bill.grant_problem.is_not(None), Bill.state != BillState.VOID)
            )
        ).unique():
            charged = bill.purchase.grant_line_id if bill.purchase else bill.grant_line_id
            if charged in heads:
                p.gaps.append(f"A bill of {bill.vendor} is not charged yet: {bill.grant_problem}")
        if used > got:
            p.gaps.append("More was used than has been received so far.")
        p.gaps.append("Use the funder's own format, and have it certified as the agreement asks. "
                      "This paper is only the figures.")  # fmt: skip
        yield p


# -- monthly reviews, from the same sections as the weekly report ----------------------


async def _sections(d: Desk, p: Text, needs: str, *keys: str) -> None:
    week = Week.of(d.period.start, d.period.end, utcnow(), ZoneInfo(d.settings.company_timezone))
    async with open_erp(d.settings) as erp:
        found = await Builder(d.session, erp, week, d.settings).build(only=keys)
    for s in found:
        p.head(s["title"])
        # The sections were first written for a week.
        for f in s["figures"]:
            label = f["label"].replace("in the week", "in the month")
            value = (
                _money(Decimal(f["value"]), f["currency"]) if f["kind"] == "money" else f["value"]
            )
            p.say(f"- {label}: {value}" + (" (needs attention)" if f["alert"] else ""))
        shown = [i for i in s["items"] if i["needs"] in (None, needs)]
        if shown:
            p.say("")
        for i in shown[:40]:
            p.say(f"- {i['text']}" + (f": {i['detail']}" if i["detail"] else ""))
        p.say(*[f"_{n}_" for n in s["notes"]])
        p.gaps += [f"{s['title']}: {g}" for g in s["gaps"]]


async def finance_pack(d: Desk) -> AsyncIterator[Text]:
    p = Text(f"Money, {d.period.name}", link="#/spending")
    p.say("Movements are for the month. Balances and open items are as of today.")
    await _sections(d, p, "finance.read", "cash", "spending", "tax")
    p.gaps.append("A management summary, not the accounts. The accountant's figures come first.")
    yield p


async def sales_review(d: Desk) -> AsyncIterator[Text]:
    p = Text(f"Sales, {d.period.name}", link="#/sales")
    await _sections(d, p, "sales.read", "sales", "customers")
    p.head("What we learned")
    p.say("[Write: why deals were won or lost, and what to change]")
    yield p


async def project_review(d: Desk) -> AsyncIterator[Text]:
    p = Text(f"Prototype projects, {d.period.name}", link="#/projects")
    await _sections(d, p, "projects.read", "projects")
    yield p


async def marketing_review(d: Desk) -> AsyncIterator[Text]:
    p = Text(f"Marketing, {d.period.name}", link="#/marketing")
    await _sections(d, p, "marketing.read", "marketing")
    latest = (
        select(ContentResult)
        .distinct(ContentResult.output_id)
        .where(ContentResult.on_date <= d.period.end)
        .order_by(ContentResult.output_id, ContentResult.on_date.desc())
        .subquery()
    )
    rows = (
        await d.session.execute(
            select(ContentOutput, latest.c.enquiries, latest.c.clicks, latest.c.views)
            .join(latest, latest.c.output_id == ContentOutput.id)
            .where(ContentOutput.state == OutputState.PUBLISHED)
        )
    ).all()
    topics: dict[str, list] = {}
    for output, *figures in rows:
        t = topics.setdefault(output.run.topic, [0, 0, 0, set()])
        for n, value in enumerate(figures):
            t[n] += value or 0
        t[3].add(CHANNELS[output.channel].label)
    best = sorted(topics.items(), key=lambda t: t[1][:3], reverse=True)[:10]
    p.head("Topics by enquiries, then clicks, then views")
    p.table(["Topic", "Enquiries", "Clicks", "Views", "Where"],
            [[name, *t[:3], ", ".join(sorted(t[3]))] for name, t in best],
            "No results are recorded yet.")  # fmt: skip
    p.gaps.append("Few posts say little. Compare topics once each has several results.")
    yield p


async def compliance_calendar(d: Desk) -> AsyncIterator[Text]:
    """What falls due in the next three months, and what is not settled."""
    on, until = today(), today() + timedelta(days=92)
    items = [
        o
        for o in (await d.session.scalars(select(Obligation).order_by(Obligation.id))).unique()
        if o.applicability != Applicability.DOES_NOT_APPLY
    ]
    if not items:
        return
    p = Text(f"Compliance calendar from {on:%d %b %Y}", link="#/compliance")
    rows = []
    for o in items:
        filing = current_filing(o)
        if filing and filing.due_on <= until:
            due = str(filing.due_on) + ("" if filing.due_confirmed else ", to be confirmed")
            rows.append((filing.due_on, [due, o.requirement, filing.period, o.authority]))
        if o.renews_on and o.renews_on <= until:
            rows.append((o.renews_on, [o.renews_on, f"Renew: {o.requirement}", "", o.authority]))
    p.head("Due in the next three months")
    p.table(["Date", "What", "Period", "Office"], [r for _, r in sorted(rows, key=lambda r: r[0])],
            "Nothing recorded falls due.")  # fmt: skip
    told = {
        "applicability_undetermined": "Nobody has decided whether it applies",
        "applicability_not_reviewed": "No professional has reviewed whether it applies",
        "no_owner": "Nobody looks after it",
        "rule_or_source_missing": "Its rule or official source is missing",
        "no_date": "It has no date",
        "rule_to_recheck": "Its rule should be checked again",
    }
    p.head("Not settled yet")
    p.table(["What", "Open question"],
            [[o.requirement, "; ".join(told[a] for a in attention(o, on) if a in told)]
             for o in items if set(told) & set(attention(o, on))], "Nothing.")  # fmt: skip
    p.gaps.append("Only what is in the register is listed. A professional decides what applies.")
    yield p


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    what: str
    needs: str
    write: Callable[[Desk], AsyncIterator[Text]]

    @property
    def edits(self) -> str:
        return self.needs.split(".")[0] + ".write"


KINDS = {
    k.key: k
    for k in (
        Kind("investor_update", "Investor update",
             "From milestones cleared for investors and verified claims.",
             "fundraising.read", investor_update),
        Kind("data_room_check", "Data room check",
             "What investors usually ask for, beside what is there.",
             "fundraising.read", data_room_check),
        Kind("grant_use", "Use of grant money",
             "For each awarded grant: received, used by head, and what was promised.",
             "fundraising.read", grant_use),
        Kind("finance_pack", "Monthly money summary",
             "Cash, runway, spending, bank, GST and TDS.", "finance.read", finance_pack),
        Kind("sales_review", "Monthly sales review",
             "Leads, deals, quotations and orders.", "sales.read", sales_review),
        Kind("marketing_review", "Monthly marketing review",
             "What was published, and which topics brought enquiries.",
             "marketing.read", marketing_review),
        Kind("project_review", "Monthly project review",
             "Milestones finished, late and coming.", "projects.read", project_review),
        # The whole register. An outside professional sees only their own part.
        Kind("compliance_calendar", "Compliance calendar",
             "What falls due in three months, and what is not settled.",
             "compliance.write", compliance_calendar),
    )
}  # fmt: skip
