"""The scheduled jobs.

Each is an async function given a :class:`Context`. One that only writes to the
database can be rehearsed: the runner gives it a session whose work is thrown
away. One that acts on the outside world needs its own rehearsal, or has none.

A job must be safe to run again after failing half way. The one that sends mail
is safe because every send is written to the ledger first and an unclear
outcome is never tried again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.settings import Settings


@dataclass
class Context:
    session: AsyncSession
    settings: Settings
    #: For the older engines, which open sessions of their own.
    maker: async_sessionmaker | None = None


Work = Callable[[Context], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Job:
    key: str
    title: str
    what: str
    #: Which side it belongs to: fundraising, sales, marketing, finance, or settings for all.
    area: str
    schedule: str
    run: Work
    #: "rollback" runs the job and keeps nothing. A function is a rehearsal of its own.
    rehearse: Work | str | None = "rollback"
    #: What a person must still agree to, in plain words.
    approval: str | None = None
    #: Further attempts after a failure, each waiting twice as long as the last.
    retries: int = 2
    minutes: int = 30


def skipped(reason: str) -> dict[str, Any]:
    return {"skipped": True, "reason": reason}


# -- sending and reading mail --------------------------------------------------


async def send_mail(ctx: Context) -> dict[str, Any]:
    from src.integrations.gmail import (
        GmailAuthError,
        GmailClient,
        GmailCredentials,
        OutreachDispatcher,
    )
    from src.investors.outreach import sync_sent as sync_investors
    from src.outreach.campaigns import run_due
    from src.outreach.sending import in_working_hours
    from src.sales.outreach import sync_sent as sync_customers

    if not in_working_hours(ctx.settings.company_timezone):
        return skipped("Outside working hours")
    try:
        client = GmailClient(GmailCredentials.from_settings())
    except GmailAuthError as exc:
        return skipped(str(exc))
    campaigns = await run_due(ctx.session, ctx.settings)
    # Queued before any provider call, so a crash cannot send twice.
    await ctx.session.commit()
    report = await OutreachDispatcher(ctx.session, client).run(limit=25)
    await sync_customers(ctx.session)
    await sync_investors(ctx.session)
    return {
        "campaigns": campaigns,
        "sent": report.sent,
        "failed": report.failed,
        # Each needs a person to confirm whether it arrived.
        "ambiguous": [o.ledger_id for o in report.ambiguous],
    }


async def rehearse_mail(ctx: Context) -> dict[str, Any]:
    """What would be queued and sent now. Contacts nobody."""
    from src.config.constants import DispatchStatus
    from src.database.models import SendLedger
    from src.outreach.campaigns import run_due

    async def reserved() -> int:
        await ctx.session.flush()
        return await ctx.session.scalar(
            select(func.count(SendLedger.id)).where(
                SendLedger.dispatch_status == DispatchStatus.RESERVED
            )
        )

    approved = await reserved()
    campaigns = await run_due(ctx.session, ctx.settings)
    total = await reserved()
    return {"already_waiting": approved, "campaigns": campaigns, "would_send": min(total, 25)}


async def read_replies(ctx: Context) -> dict[str, Any]:
    from src.integrations.gmail import GmailAuthError, GmailClient, GmailCredentials
    from src.outreach.inbox import sync_replies

    try:
        client = GmailClient(GmailCredentials.from_settings())
        if not await client.able_to("read"):
            return skipped("Reading the mailbox is not allowed")
    except GmailAuthError as exc:
        return skipped(str(exc))
    return await sync_replies(ctx.session, client, ctx.settings)


# -- finding people and money --------------------------------------------------


async def find_leads(ctx: Context) -> dict[str, Any]:
    from src.outreach.people import SYSTEM
    from src.sales.leadgen import nightly
    from src.search_engines.manager import licensed_search

    if not ctx.settings.lead_discovery_nightly:
        return skipped("LEAD_DISCOVERY_NIGHTLY is off")
    if (search := licensed_search()) is None:
        return skipped("No search provider is configured")
    return await nightly(ctx.session, SYSTEM, search)


async def rehearse_leads(ctx: Context) -> dict[str, Any]:
    """Which segments would be searched. Searching costs money, so nothing is."""
    from src.sales.models import SalesSegment

    names = await ctx.session.scalars(
        select(SalesSegment.name)
        .where(SalesSegment.is_active)
        .order_by(SalesSegment.last_searched_at.asc().nulls_first(), SalesSegment.id)
        .limit(2)
    )
    return {"would_search": list(names), "is_on": ctx.settings.lead_discovery_nightly}


async def _active_rounds(ctx: Context) -> list[Any]:
    from src.config.constants import RoundStatus
    from src.database.models import FundraisingRound

    query = select(FundraisingRound).where(FundraisingRound.status == RoundStatus.ACTIVE)
    return list(await ctx.session.scalars(query.order_by(FundraisingRound.id)))


async def find_investors(ctx: Context) -> dict[str, Any]:
    from src.investors.desk import InvestorDesk
    from src.outreach.people import SYSTEM
    from src.search_engines.manager import licensed_search

    if not ctx.settings.investor_discovery_weekly:
        return skipped("INVESTOR_DISCOVERY_WEEKLY is off")
    if (search := licensed_search()) is None:
        return skipped("No search provider is configured")
    counts = {"found": 0, "searched": 0, "failed_searches": 0}
    for round_ in await _active_rounds(ctx):
        if not round_.sectors:
            continue
        result = await InvestorDesk(ctx.session, SYSTEM, ctx.settings).discover(round_, search)
        counts["found"] += len(result["created"])
        counts["searched"] += len(result["queries"])
        counts["failed_searches"] += len(result["errors"])
        await ctx.session.commit()
    return counts


async def rehearse_investors(ctx: Context) -> dict[str, Any]:
    """Which rounds would be searched for. Searching costs money, so nothing is."""
    names = [r.name for r in await _active_rounds(ctx) if r.sectors]
    return {"would_search_for": names, "is_on": ctx.settings.investor_discovery_weekly}


async def research_investors(ctx: Context) -> dict[str, Any]:
    from src.investors.desk import read_and_score
    from src.outreach.people import SYSTEM

    return await read_and_score(ctx.session, SYSTEM, ctx.settings)


async def find_grants(ctx: Context) -> dict[str, Any]:
    from src.grants.programmes import search_sources

    return await search_sources(ctx.session, ctx.settings)


async def grant_deadlines(ctx: Context) -> dict[str, Any]:
    """A report, never an application: that is weeks of a person's work."""
    from src.company.profile import load_profile
    from src.config.constants import OpportunityType
    from src.database.models import Opportunity
    from src.grants import Urgency, rank_grants
    from src.grants.applications import company_profile, grant_of

    rows = await ctx.session.scalars(
        select(Opportunity).where(
            Opportunity.is_active, Opportunity.opportunity_type == OpportunityType.GRANT
        )
    )
    grants = [replace(grant_of(o), country=None) for o in rows]
    profile = await load_profile(ctx.session, ctx.settings)
    ranked = rank_grants(grants, company_profile(ctx.settings, profile))
    urgent = [r for r in ranked if r.urgency in (Urgency.CRITICAL, Urgency.URGENT)]
    return {
        "assessed": len(ranked),
        "urgent": len(urgent),
        "names": [r.grant.name for r in urgent[:20]],
    }


async def crawl(ctx: Context) -> dict[str, Any]:
    from src.crawler.engine import CrawlerEngine

    return await CrawlerEngine().run_full_crawl()


async def deep_crawl(ctx: Context) -> dict[str, Any]:
    from src.crawler.engine import CrawlerEngine

    return await CrawlerEngine().crawl_opportunities(
        sectors=["ai", "drone", "robotics", "aerospace", "defence"],
        countries=["india", "usa", "uk", "israel", "singapore"],
    )


async def check_addresses(ctx: Context) -> dict[str, Any]:
    from src.database.models import Contact
    from src.database.types import utcnow
    from src.email_verification.validator import EmailValidator

    contacts = [
        c
        for c in await ctx.session.scalars(
            select(Contact)
            .where(Contact.email_status.in_(["unverified", "unknown"]), Contact.email.is_not(None))
            .limit(100)
        )
        if c.email
    ]
    results = await EmailValidator().batch_verify_async([c.email for c in contacts])
    for contact, verification in zip(contacts, results, strict=True):
        contact.email_status = verification.status
        contact.email_verified_at = utcnow()
    return {"verified": len(contacts)}


async def deduplicate(ctx: Context) -> dict[str, Any]:
    from src.deduplication.engine import DeduplicationEngine

    return await DeduplicationEngine().deduplicate_all()


async def rank(ctx: Context) -> dict[str, Any]:
    from src.company.ranking import rank_all

    return {"ranked": await rank_all(ctx.session, ctx.settings)}


async def prepare_content(ctx: Context) -> dict[str, Any]:
    from src.ai_engine.agents.providers import get_default_model
    from src.marketing.service import prepare

    return await prepare(ctx.maker, ctx.settings, get_default_model())


async def rehearse_content(ctx: Context) -> dict[str, Any]:
    """Which plans would start a topic. Writes nothing and asks no language model."""
    from src.compliance.service import today
    from src.marketing.models import ContentPlan

    plans = await ctx.session.scalars(
        select(ContentPlan).where(ContentPlan.is_active, ContentPlan.next_on <= today())
    )
    return {"would_start": [p.topics[p.used] for p in plans if p.used < len(p.topics)]}


# -- keeping people on track ---------------------------------------------------


async def deadlines(ctx: Context) -> dict[str, Any]:
    from src.compliance.service import sweep
    from src.core.work import sweep_deadlines
    from src.documents.service import sweep as sweep_documents

    raised = await sweep(ctx.session)
    # Each part is kept even if the next fails.
    await ctx.session.commit()
    papers = await sweep_documents(ctx.session)
    await ctx.session.commit()
    return await sweep_deadlines(ctx.session) | {"compliance": raised, "documents": papers}


async def follow_ups(ctx: Context) -> dict[str, Any]:
    from src.crm.followups import raise_follow_ups

    return await raise_follow_ups(ctx.session, ctx.settings)


async def bank_lines(ctx: Context) -> dict[str, Any]:
    from src.banking.feeds import FeedNotConfiguredError, configured
    from src.banking.service import run

    try:
        feed = configured(ctx.settings)
    except FeedNotConfiguredError:
        # Statements read in by hand are still matched.
        feed = None
    return await run(ctx.session, ctx.settings, feed)


async def rehearse_bank(ctx: Context) -> dict[str, Any]:
    """What waits, without asking the bank."""
    from src.banking.service import waiting

    count, amount = await waiting(ctx.session)
    return {"open_lines": count, "amount": str(amount)}


async def tax_papers(ctx: Context) -> dict[str, Any]:
    from src.tax.service import daily

    return await daily(ctx.session, ctx.settings)


async def workflow_rules(ctx: Context) -> dict[str, Any]:
    from src.workflows.service import run_rules

    return await run_rules(ctx.session)


async def watch_over(ctx: Context) -> dict[str, Any]:
    from src.crm.watch import watch

    return await watch(ctx.session, ctx.settings)


async def brief(ctx: Context) -> dict[str, Any]:
    from src.crm.watch import morning_brief

    return await morning_brief(ctx.session, ctx.settings)


async def share_out(ctx: Context) -> dict[str, Any]:
    from src.tasks.assign import share_out as run
    from src.tasks.service import run_repeats

    repeats = await run_repeats(ctx.session)
    return repeats | await run(ctx.session)


async def stuck_work(ctx: Context) -> dict[str, Any]:
    from src.tasks.assign import escalate

    return await escalate(ctx.session)


async def look_over_access(ctx: Context) -> dict[str, Any]:
    from src.core.access import protect, review
    from src.core.accounts import tidy

    told = (await review(ctx.session))["told"] + (await protect(ctx.session))["told"]
    return {"told": told, "forgotten": await tidy(ctx.session)}


async def brief_mail(ctx: Context) -> dict[str, Any]:
    from src.crm.watch import mail_briefs

    return await mail_briefs(ctx.session, ctx.settings)


async def rehearse_brief_mail(ctx: Context) -> dict[str, Any]:
    """Who asked for it. Sends nothing."""
    from src.core.models import User

    query = select(func.count()).select_from(User).where(User.is_active, User.wants_mail)
    return {"asked_for_it": await ctx.session.scalar(query)}


async def funding_autopilot(ctx: Context) -> dict[str, Any]:
    from src.ai_engine.agents.providers import RefusingModel, get_outreach_model
    from src.funding.plans import due, run_due
    from src.search_engines.manager import licensed_search

    if not await due(ctx.session):
        return skipped("No search is due")
    model = await get_outreach_model()
    if isinstance(model, RefusingModel):
        return skipped(model.reason)
    # Not held while websites are read: this takes minutes.
    await ctx.session.rollback()
    return await run_due(ctx.maker, ctx.settings, model, search=licensed_search())


async def rehearse_funding(ctx: Context) -> dict[str, Any]:
    """Which searches would run. Searches nothing."""
    from src.funding.plans import due

    return {"due": [p.subject for p in await due(ctx.session)]}


async def prepare_papers(ctx: Context) -> dict[str, Any]:
    from src.prepared.service import prepare

    return await prepare(ctx.session, ctx.settings)


async def weekly_report(ctx: Context) -> dict[str, Any]:
    from src.outreach.people import SYSTEM
    from src.reports.service import ReportError, prepare_if_due

    try:
        report = await prepare_if_due(ctx.session, SYSTEM, ctx.settings)
    except ReportError as exc:
        # A person prepared it in the same moment.
        return skipped(str(exc))
    return {"report": report.id} if report else skipped("Not due")


_ALL = (
    Job(
        "send-mail", "Send approved email",
        "Queues campaign steps that are due and delivers approved messages, in working hours.",
        "settings", "*/15 * * * *", send_mail, rehearse_mail,
        "Only messages and campaigns a person approved are sent, unless a side was "
        "deliberately put in controlled sending.",
        # The next run comes in fifteen minutes; a retry would add nothing.
        retries=0, minutes=20,
    ),
    Job(
        "read-replies", "Read replies",
        "Reads answers to our own messages, works out what they mean and stops sequences.",
        "settings", "5,20,35,50 * * * *", read_replies,
        approval="Reads the mailbox only if its owner allowed it.", retries=0, minutes=20,
    ),
    Job(
        "raise-follow-ups", "Raise follow-ups",
        "Turns follow-up dates, unanswered proposals, open diligence requests, grant "
        "deadlines, coming meetings and stalled deals into tasks for their owners.",
        "settings", "0 8 * * *", follow_ups,
    ),
    Job(
        "task-deadlines", "Remind about deadlines",
        "Notifies people whose tasks are due soon or late, and raises tasks for compliance dates "
        "and for documents that run out or renew.",
        "settings", "10 * * * *", deadlines,
    ),
    Job(
        "find-leads", "Find new customers",
        "Searches the market segments that waited longest and reads new company websites.",
        "sales", "50 1 * * *", find_leads, rehearse_leads,
        "Searching costs money; it must also be allowed in Settings.", retries=1, minutes=60,
    ),
    Job(
        "find-investors", "Find new investors",
        "Searches the web for firms that may suit each active round. Finds firms, never people.",
        "fundraising", "20 1 * * 1", find_investors, rehearse_investors,
        "Searching costs money; it must also be allowed in Settings.", retries=1, minutes=60,
    ),
    Job(
        "research-investors", "Read and score investors",
        "Reads the public websites of firms in active rounds, at most 15 a night, and scores "
        "every investor again. What it reads stays unverified until a person checks it.",
        "fundraising", "20 2 * * *", research_investors, None, retries=1, minutes=60,
    ),
    Job(
        "find-grants", "Find grants",
        "Reads the listed official funding pages. Weekly, because they change slowly.",
        "fundraising", "0 9 * * 2", find_grants, minutes=60,
    ),
    Job(
        "grant-deadlines", "Check grant deadlines",
        "Lists the grants that close soon, most urgent first.",
        "fundraising", "30 7 * * *", grant_deadlines,
    ),
    Job(
        "funding-autopilot", "Investor and grant autopilot",
        "Runs the investor and grant searches switched on in Fundraising and Grants: finds, "
        "reads and weighs them, and prepares drafts if asked to.",
        "fundraising", "40 2 * * *", funding_autopilot, rehearse_funding,
        "Only searches a person switched on. It prepares drafts; it never writes to an investor "
        "and never submits an application.",
        retries=0, minutes=60,
    ),
    Job(
        "crawl-opportunities", "Crawl funding opportunities",
        "Reads the configured opportunity sources.",
        "fundraising", "30 2 * * *", crawl, None, minutes=60,
    ),
    Job(
        "deep-crawl", "Crawl funding opportunities in depth",
        "A wider weekly search across sectors and countries.",
        "fundraising", "30 3 * * 0", deep_crawl, None, minutes=60,
    ),
    Job(
        "check-addresses", "Check email addresses",
        "Checks up to 100 imported addresses that were never verified. Sends nothing.",
        "fundraising", "30 4 * * *", check_addresses,
    ),
    Job(
        "deduplicate", "Remove duplicate records",
        "Merges exact duplicates among crawled opportunities, investors and contacts.",
        "fundraising", "30 5 * * 1", deduplicate, None,
    ),
    Job(
        "rank-opportunities", "Rank opportunities",
        "Scores each opportunity against the company profile.",
        "fundraising", "30 6 * * *", rank,
    ),
    Job(
        "prepare-content", "Prepare marketing content",
        "Starts the next topic of each content plan that is due, and writes drafts still missing.",
        "marketing", "0 2 * * *", prepare_content, rehearse_content,
        "Makes drafts only. An approver decides on each text and a person publishes it.",
    ),
    Job(
        "workflow-rules", "Follow the workflow rules",
        "Looks at what happened and which dates come up, and hands out the tasks of the rules "
        "you switched on.",
        "settings", "*/5 * * * *", workflow_rules,
        approval="A rule can create tasks and tell people. It cannot send, pay or approve.",
    ),
    Job(
        "watch", "Watch money, grants and what waits",
        "Tells the people concerned when a budget is nearly used, money gets short, a monthly "
        "bill is missing, a new grant may suit, a decision waits or a meeting has no outcome.",
        "settings", "15 9 * * *", watch_over,
        approval="Notices inside the application only. Nothing is sent outside.",
    ),
    Job(
        "morning-brief", "Morning brief",
        "One line for each person: tasks due and late, decisions waiting and today's meetings.",
        "settings", "35 7 * * *", brief,
    ),
    Job(
        "share-out-tasks", "Share out tasks",
        "Makes repeating tasks when their day comes, brings work nobody has to the team that "
        "takes it, and gives it to the member who fits and has room where the team allows that.",
        "settings", "2-59/5 * * * *", share_out,
        approval="It gives out only what nobody has. A person's own choice is never changed.",
    ),
    Job(
        "stuck-work", "Notice stuck work",
        "Tells team leads and the people who asked about tasks that are blocked, late, wait "
        "for review or were taken by nobody.",
        "settings", "50 8 * * 1-6", stuck_work,
    ),
    Job(
        "look-over-access", "Look over access",
        "Reminds people of access that ends or is no longer used, and of the second sign-in "
        "step. Forgets old sign-in notes and spent links.",
        "settings", "25 5 * * *", look_over_access,
        approval="It takes nothing away. An administrator decides.",
    ),
    Job(
        "brief-mail", "Mail the morning brief",
        "Sends the morning brief to colleagues who asked for it by email.",
        "settings", "45 7 * * *", brief_mail, rehearse_brief_mail,
        "Goes only to colleagues with a confirmed address who switched it on themselves.",
        # An unclear outcome is not tried again: better one brief missing than two.
        retries=0,
    ),
    Job(
        "prepare-papers", "Write the monthly papers",
        "Prepares last month's investor update, use of grant money, money summary, sales, "
        "marketing and project reviews, data room check and compliance calendar from the records.",
        "settings", "10 6 * * *", prepare_papers,
        approval="A person finishes and uses each paper. None is sent, and an edited one is "
        "never written over.", minutes=20,
    ),
    Job(
        "read-bank", "Read and match bank lines",
        "Reads new transactions where a bank feed is connected, ties lines to payments and "
        "receipts, applies the rules and keeps the cash balance current.",
        "finance", "35 */2 * * *", bank_lines, rehearse_bank,
        "Reads only. It pays nothing, and money received is recorded only by a person.",
    ),
    Job(
        "tax-papers", "Prepare the tax papers",
        "Fills in tax details from the portal's statement and earlier bills as suggestions, "
        "works out last month's GST and TDS papers again, and closes the approved ones.",
        "finance", "40 6 * * *", tax_papers,
        approval="A person confirms each bill, and the accountant approves each paper. "
        "Nothing is filed or paid.",
    ),
    Job(
        "weekly-report", "Prepare the weekly report",
        "Prepares last week's report once, on Monday morning or as soon as possible after.",
        "settings", "25 * * * *", weekly_report,
        approval="A person reviews the report before it counts as final.",
    ),
)  # fmt: skip
JOBS: dict[str, Job] = {job.key: job for job in _ALL}
