"""The only things agents can do. Each is one call to a service that checks for itself."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from src.agents.base import Context, Line, Tool
from src.company.profile import CATALOGUE, load_profile
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
)
from src.grants.applications import Applications
from src.grants.models import GrantApplication, GrantDetail, GrantSource
from src.grants.programmes import Programmes, as_rule, eligibility_of, search_sources
from src.investors.desk import InvestorDesk
from src.investors.models import DataRoomFile, FileAccess, InvestorActivity
from src.investors.outreach import InvestorOutreach
from src.projects.service import for_investors
from src.sales.leadgen import LeadFinder
from src.sales.models import (
    AccountFinding,
    CustomerRequirement,
    Product,
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesLead,
    SalesOpportunity,
    SalesSegment,
    SiteAssessment,
)
from src.sales.outreach import SalesOutreach, verified_claims
from src.sales.pipeline import Pipeline

TOOLS: dict[str, Tool] = {}


def tool(needs: str, what: str, *, writes: bool = False):
    def register(call):
        TOOLS[call.__name__] = Tool(call.__name__, what, needs, call, writes)
        return call

    return register


async def _get(ctx: Context, model: Any, record_id: int) -> Any:
    row = await ctx.session.get(model, record_id)
    if row is None:
        raise LookupError(f"No {model.__tablename__} {record_id}")
    return row


def _desk(ctx: Context) -> InvestorDesk:
    return InvestorDesk(ctx.session, ctx.by, ctx.settings)


def _search() -> Any:
    from src.sales.errors import SalesError
    from src.search_engines.manager import licensed_search

    if (search := licensed_search()) is None:
        raise SalesError("No search provider is configured. Add a key in Settings.")
    return search


# -- the company ---------------------------------------------------------------


async def _company(ctx: Context) -> list[Line]:
    profile = await load_profile(ctx.session, ctx.settings)
    lines = [
        Line(
            text=f"{CATALOGUE[key][0]}: {_plain(known.value)}",
            source=known.source_url,
            checked=known.verified,
        )
        for key, known in profile.facts.items()
        if key != "prior_support" and known.is_so
    ]
    return lines + [Line(text=c, checked=True) for c in await verified_claims(ctx.session)]


def _plain(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


@tool("fundraising.read", "Read the company profile and verified product claims")
async def company_for_investors(ctx: Context) -> list[Line]:
    return await _company(ctx)


@tool("sales.read", "Read the company profile and verified product claims")
async def company_for_customers(ctx: Context) -> list[Line]:
    return await _company(ctx)


# -- grants --------------------------------------------------------------------


@tool("fundraising.write", "Read one listed official funding page and save programmes", writes=True)
async def read_grant_source(ctx: Context, source_id: int) -> tuple[GrantSource, dict[str, int]]:
    source = await _get(ctx, GrantSource, source_id)
    counts = await search_sources(ctx.session, ctx.settings, only=source_id)
    await ctx.session.refresh(source)
    return source, counts


@tool("fundraising.read", "Read one grant programme, its rules and our eligibility")
async def grant_programme(ctx: Context, opportunity_id: int):
    service = Programmes(ctx.session, ctx.by, ctx.settings)
    row = await service.get(opportunity_id)
    eligibility = (await eligibility_of(ctx.session, [row], ctx.settings))[row.id]
    return (
        row,
        await ctx.session.get(GrantDetail, row.id),
        [as_rule(r) for r in await service.rules(row)],
        eligibility,
    )


@tool("fundraising.read", "Read one grant application")
async def grant_application(ctx: Context, application_id: int) -> GrantApplication:
    return await Applications(ctx.session, ctx.by, ctx.settings).get(application_id)


@tool("fundraising.write", "Write the first draft of a grant application", writes=True)
async def draft_grant(ctx: Context, item: GrantApplication) -> GrantApplication:
    return await Applications(ctx.session, ctx.by, ctx.settings).prepare_draft(item)


# -- investors -----------------------------------------------------------------


@tool("fundraising.write", "Search the web for investor firms, and save them", writes=True)
async def find_investors(ctx: Context, round_id: int) -> dict[str, Any]:
    round_ = await _get(ctx, FundraisingRound, round_id)
    return await _desk(ctx).discover(round_, _search())


@tool("fundraising.write", "Read an investor's own website, and save what it says", writes=True)
async def read_investor_site(ctx: Context, firm_id: int) -> tuple[InvestorFirm, dict[str, Any]]:
    firm = await _get(ctx, InvestorFirm, firm_id)
    return firm, await _desk(ctx).research(firm)


@tool("fundraising.write", "Score how well an investor fits, with reasons", writes=True)
async def score_investor(ctx: Context, target_id: int) -> dict[str, Any]:
    return await _desk(ctx).score(await _get(ctx, InvestorTarget, target_id))


@tool("fundraising.read", "Read one investor's facts, people, conversation and requests")
async def investor_brief(ctx: Context, target_id: int) -> dict[str, Any]:
    return await _desk(ctx).brief(await _get(ctx, InvestorTarget, target_id))


@tool("fundraising.write", "Save a draft message to an investor", writes=True)
async def draft_to_investor(ctx: Context, person_id: int, target_id: int, purpose: Any) -> Any:
    service = InvestorOutreach(ctx.session, ctx.by, ctx.settings)
    return service, await service.draft(
        await _get(ctx, InvestorPerson, person_id),
        await _get(ctx, InvestorTarget, target_id),
        purpose,
        sender=ctx.sender,
    )


@tool("fundraising.read", "Read a round's progress and how its pipeline moves")
async def round_progress(ctx: Context, round_id: int):
    round_ = await _get(ctx, FundraisingRound, round_id)
    desk = _desk(ctx)
    return round_, await desk.pipeline.progress(round_id), await desk.analytics(round_)


@tool("fundraising.read", "Read finished milestones whose wording was cleared for investors")
async def milestones_for_investors(ctx: Context) -> list[Line]:
    return [
        Line(
            text=f"{m.completed_on:%d %B %Y}: {m.investor_note}",
            source=f"Milestone {m.id}",
            checked=True,
        )
        for m in await for_investors(ctx.session)
    ]


@tool("fundraising.read", "List the files in the data room, without opening them")
async def data_room_files(ctx: Context) -> list[DataRoomFile]:
    rows = await ctx.session.scalars(
        select(DataRoomFile).where(DataRoomFile.withdrawn_at.is_(None)).order_by(DataRoomFile.title)
    )
    return list(rows)


@tool("fundraising.read", "Read one investor's reply")
async def investor_reply(ctx: Context, reply_id: int) -> InvestorActivity:
    row = await _get(ctx, InvestorActivity, reply_id)
    if row.reply_class is None:
        raise LookupError(f"No reply {reply_id}")
    return row


async def _meeting(ctx: Context, meeting_id: int, sales: bool) -> tuple[InvestorMeeting, dict]:
    from src.meetings.service import Meetings

    meeting = await _get(ctx, InvestorMeeting, meeting_id)
    if bool(meeting.account_id) != sales:
        raise LookupError(f"No meeting {meeting_id}")
    return meeting, await Meetings(ctx.session, ctx.by, ctx.settings).prepare(meeting)


@tool("fundraising.read", "Read the preparation sheet of a meeting with an investor")
async def investor_meeting(ctx: Context, meeting_id: int):
    return await _meeting(ctx, meeting_id, sales=False)


# -- customers -----------------------------------------------------------------


@tool("sales.write", "Search the web for companies in a segment, and save them", writes=True)
async def find_customers(ctx: Context, segment_id: int) -> dict[str, Any]:
    segment = await _get(ctx, SalesSegment, segment_id)
    return await Pipeline(ctx.session, ctx.by).discover(segment, _search())


@tool("sales.write", "Read a company's own website, and save what it publishes", writes=True)
async def read_customer_site(ctx: Context, account_id: int) -> tuple[SalesAccount, dict[str, Any]]:
    account = await _get(ctx, SalesAccount, account_id)
    return account, await LeadFinder(ctx.session, ctx.by).research(account)


@tool("sales.read", "Read a company's contacts and what its website publishes")
async def customer_contacts(ctx: Context, account_id: int):
    account = await _get(ctx, SalesAccount, account_id)
    people = await ctx.session.scalars(
        select(SalesContact).where(SalesContact.account_id == account_id).order_by(SalesContact.id)
    )
    findings = await ctx.session.scalars(
        select(AccountFinding).where(
            AccountFinding.account_id == account_id, AccountFinding.is_dismissed.is_(False)
        )
    )
    return account, list(people), list(findings)


@tool("sales.read", "Read a lead, its assessments and the weights")
async def lead_assessment(ctx: Context, lead_id: int):
    lead = await _get(ctx, SalesLead, lead_id)
    return lead, await Pipeline(ctx.session, ctx.by).weights()


@tool("sales.write", "Save a draft message to a customer", writes=True)
async def draft_to_customer(ctx: Context, contact_id: int, lead_id: int, purpose: Any) -> Any:
    service = SalesOutreach(ctx.session, ctx.by, ctx.settings)
    return service, await service.draft(
        await _get(ctx, SalesContact, contact_id),
        await _get(ctx, SalesLead, lead_id),
        purpose,
        sender=ctx.sender,
    )


@tool("sales.read", "Read one customer's reply")
async def customer_reply(ctx: Context, reply_id: int) -> SalesActivity:
    row = await _get(ctx, SalesActivity, reply_id)
    if row.reply_class is None:
        raise LookupError(f"No reply {reply_id}")
    return row


@tool("sales.read", "Read the preparation sheet of a meeting with a customer")
async def customer_meeting(ctx: Context, meeting_id: int):
    return await _meeting(ctx, meeting_id, sales=True)


@tool("sales.read", "Read a deal, its requirements, sites and the products we sell")
async def deal(ctx: Context, opportunity_id: int) -> dict[str, Any]:
    item = await _get(ctx, SalesOpportunity, opportunity_id)

    async def rows(model, *where):
        found = await ctx.session.scalars(select(model).where(*where).order_by(model.id))
        return list(found.unique())

    about = CustomerRequirement.opportunity_id == item.id
    if item.lead_id:
        about |= CustomerRequirement.lead_id == item.lead_id
    return {
        "deal": item,
        "needs": await rows(CustomerRequirement, about),
        "sites": await rows(SiteAssessment, SiteAssessment.opportunity_id == item.id),
        "products": await rows(Product, Product.is_active.is_(True)),
    }


@tool("sales.read", "Read the open deals and the forecast")
async def sales_pipeline(ctx: Context) -> tuple[list[dict[str, Any]], list[SalesOpportunity]]:
    from src.sales.enums import OpportunityStage

    deals = await ctx.session.scalars(
        select(SalesOpportunity)
        .where(
            SalesOpportunity.stage.not_in(
                [OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE]
            )
        )
        .order_by(SalesOpportunity.id)
    )
    return await Pipeline(ctx.session, ctx.by).forecast(), list(deals.unique())


# -- marketing -----------------------------------------------------------------


@tool("marketing.write", "Read one content brief, public company facts and verified claims")
async def content_brief(ctx: Context, output_id: int):
    from src.marketing.service import OPEN, ContentError, Studio

    studio = Studio(ctx.session, ctx.by, ctx.settings)
    output = await studio.output(output_id)
    if output.state not in OPEN:
        raise ContentError(f"This is {output.state.value} and can no longer change")
    baseline = await studio.baseline(output)
    # Nothing stays locked while a language model writes.
    await ctx.session.commit()
    return output, baseline


@tool("marketing.write", "Save the draft with its brief", writes=True)
async def save_content(
    ctx: Context, output_id: int, version: int, text: str, writer: str, note: str
):
    from src.marketing.service import Studio

    studio = Studio(ctx.session, ctx.by, ctx.settings)
    await studio.store(output_id, version, text, writer, note)
    return await studio.output(output_id)


# -- both sides ----------------------------------------------------------------


@tool("agents.read", "List what waits for the person who asks")
async def my_actions(ctx: Context) -> list[dict[str, Any]]:
    from src.crm.actions import next_actions

    return await next_actions(ctx.session, ctx.by)


@tool("agents.write", "Turn dates and silences into tasks", writes=True)
async def raise_tasks(ctx: Context) -> dict[str, int]:
    from src.crm.followups import raise_follow_ups

    return await raise_follow_ups(ctx.session, ctx.settings)


@tool("agents.read", "List people nobody has been in touch with, on the sides the person may see")
async def quiet_relationships(ctx: Context, days: int) -> list[dict[str, Any]]:
    from src.crm.relationships import quiet

    return await quiet(ctx.session, ctx.by, days=days)


@tool("reports.read", "Read the latest weekly report, as far as the person may see it")
async def weekly_figures(ctx: Context) -> dict[str, Any] | None:
    from src.reports.models import WeeklyReport
    from src.reports.service import for_caller

    report = await ctx.session.scalar(
        select(WeeklyReport).order_by(WeeklyReport.week_start.desc()).limit(1)
    )
    if report is None:
        return None
    return for_caller(report, ctx.by) | {"id": report.id, "week_end": report.week_end}


@tool("agents.read", "Count open work in each pipeline the person may see")
async def pipeline_counts(ctx: Context) -> list[Line]:
    from src.crm.relationships import pipeline_lines

    return [Line(text=t) for t in await pipeline_lines(ctx.session, ctx.by)]


CLEARED = FileAccess.INVESTORS
