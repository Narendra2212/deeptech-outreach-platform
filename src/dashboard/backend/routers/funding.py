"""AI for fundraising and grants: starting it, following it, and using what it found.

Nothing here writes to an investor or submits an application. A campaign made
here is a draft that a person completes, reads and approves on its own page.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import func, select

from src.ai_engine.agents.providers import RefusingModel, get_outreach_model
from src.ai_engine.agents.thinker import Thinker
from src.company.profile import load_profile
from src.config.constants import MeetingStatus, OpportunityType
from src.config.settings import get_settings
from src.core.audit import json_safe, record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.campaigns import DailyLimit, Name, campaign_out
from src.dashboard.backend.routers.common import In, as_download, find, out, refusals
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    Opportunity,
    ResearchClaim,
)
from src.database.types import utcnow
from src.funding import grants, investors, plans, writing
from src.funding.models import FundingWork, WorkKind
from src.funding.pdf import render
from src.funding.work import FundingError, latest, queue, stop, work_out
from src.grants.applications import Applications
from src.grants.models import GrantApplication, GrantDetail, GrantState
from src.investors.desk import known_facts
from src.investors.models import InvestorActivity
from src.outreach.assistant import ranked
from src.outreach.campaigns import Campaigns
from src.outreach.models import Audience, Campaign, CampaignProspect, CampaignState
from src.sales.enums import ReplyClass
from src.utils.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api", tags=["funding"])

Website = Annotated[str, Field(min_length=3, max_length=500)]


def hand_over(work_id: int) -> bool:
    """Tell a worker. False when it cannot be reached."""
    from src.scheduler.tasks import do_funding_work

    try:
        do_funding_work.apply_async((work_id,), retry=False)
        return True
    except Exception as exc:  # noqa: BLE001 - any broker failure means the same here
        logger.warning("Could not reach the worker", error=type(exc).__name__)
        return False


async def _begin(session, caller, kind: WorkKind, subject: str, brief: dict | None = None):
    """Record the work, then hand it over, so the worker always finds it."""
    model = await get_outreach_model()
    if isinstance(model, RefusingModel):
        raise FundingError(model.reason)
    work = await queue(session, caller, kind, subject, brief)
    await session.commit()
    if not hand_over(work.id):
        work.state, work.step = "failed", "The background worker is not running"
        await session.commit()
    await session.refresh(work)
    return {"work": work_out(work)}


async def _ai(session) -> dict[str, Any]:
    """Whether AI is there, and how much of the day's limit is used. Never a key."""
    model, settings = await get_outreach_model(), get_settings()
    ready = not isinstance(model, RefusingModel)
    counter = Thinker(session, settings, model)
    await counter.count_spent()
    return {
        "ready": ready,
        "name": model.provider if ready else None,
        "missing": None if ready else model.reason,
        "used_percent": (
            min(100, round(100 * counter.spent_before / settings.outreach_tokens))
            if settings.outreach_tokens
            else 100
        ),
    }


def _gmail() -> bool:
    s = get_settings()
    return all(
        (s.gmail_client_id, s.gmail_client_secret, s.gmail_refresh_token, s.gmail_sender_address)
    )


# -- following the work ------------------------------------------------------------------


@router.get("/fundraising/work/{work_id}")
async def get_work(work_id: int, session: Session):
    """How far it has come. Small, because the page asks often."""
    return {"work": work_out(await find(session, FundingWork, work_id))}


@router.post("/fundraising/work/{work_id}/stop")
async def stop_work(work_id: int, session: Session, caller: Caller):
    """Stop after the item in hand. What is finished stays."""
    async with refusals():
        work = await stop(session, caller, work_id)
        await session.commit()
        await session.refresh(work)
    return {"work": work_out(work)}


# -- investors for a round ------------------------------------------------------------------


class SearchIn(In):
    who: Annotated[str, Field(min_length=3, max_length=300)]
    places: Annotated[str, Field(min_length=2, max_length=200)] = "India"
    how_many: Annotated[int, Field(ge=1, le=investors.MOST_FIRMS)] = 10
    websites: Annotated[list[Website], Field(max_length=50)] = []
    #: Off when only the websites given are wanted.
    search: bool = True


class LetterIn(In):
    """What the emails say, for the campaign made from the investors found."""

    sender_name: Name
    topic: Annotated[str, Field(min_length=3, max_length=200)]
    ask: Annotated[str, Field(min_length=3, max_length=300)]


class InvestorSearchIn(SearchIn):
    kinds: Annotated[list[Literal[tuple(investors.KINDS)]], Field(max_length=10)] = []  # type: ignore
    #: Make a campaign draft from the best ones found.
    prepare: LetterIn | None = None


class PlanIn(In):
    every_days: Annotated[int, Field(ge=1, le=90)] = 7
    is_on: bool = True


class InvestorPlanIn(PlanIn):
    brief: InvestorSearchIn


def _search_brief(payload: SearchIn) -> dict[str, Any]:
    if not payload.search and not payload.websites:
        raise FundingError("Give at least one website, or let AI search")
    brief = payload.model_dump()
    letter = brief.get("prepare")
    if isinstance(letter, dict):
        brief |= letter | {"prepare": True}
    return brief


def _check(key: str, done: Any, text: str, link: str | None = None) -> dict[str, Any]:
    return {"key": key, "done": bool(done), "text": text, "link": link}


@router.get("/fundraising/rounds/{round_id}/autopilot")
async def round_autopilot(round_id: int, session: Session, caller: Caller):
    """Everything the round's guided page needs: what is ready, running, found and next."""
    round_ = await find(session, FundraisingRound, round_id)
    subject = f"round:{round_id}"
    history = await latest(session, subject, 6)
    pitch = (await latest(session, f"pitch:{round_id}") or [None])[0]
    profile = await load_profile(session, get_settings())
    ai = await _ai(session)
    targets = list(
        await session.scalars(select(InvestorTarget).where(InvestorTarget.round_id == round_id))
    )
    campaigns = list(
        await session.scalars(
            select(Campaign).where(Campaign.round_id == round_id).order_by(Campaign.id.desc())
        )
    )
    verdicts = [(t.analysis or {}).get("verdict") for t in targets]
    written = (round_.pitch or {}).get("sections") or []
    return {
        "round": out(round_),
        "ai": ai,
        "work": work_out(history[0]) if history else None,
        "history": [work_out(w) for w in history[1:]],
        "pitch_work": work_out(pitch),
        "pitch_is_checked": bool(written)
        and (round_.pitch or {}).get("of") == writing.mark_of(writing.compose(written)),
        "plan": plans.plan_out(await plans.plan_of(session, subject)),
        "brief": investors.starting_brief(round_),
        "kinds": investors.KINDS,
        "most": investors.MOST_FIRMS,
        "ready": [
            _check("amount", round_.target_amount, "How much you are raising"),
            _check(
                "cheque", round_.minimum_check or round_.maximum_check, "Cheque size you accept"
            ),
            _check("sectors", round_.sectors, "Sectors, so there is something to match"),
            _check("thesis", round_.thesis, "Why somebody should invest"),
            _check("funds", round_.use_of_funds, "What the money is for"),
            _check(
                "company",
                profile.get("product") and profile.get("stage"),
                "Product and stage in the company profile",
                "#/company",
            ),
            _check("pitch", written, "A written summary of the round"),
            _check("ai", ai["ready"], "An AI key", "#/studio"),
            _check("gmail", _gmail(), "Gmail connected for sending", "#/settings"),
        ],
        "counts": {
            "found": len(targets),
            "read": sum(v is not None for v in verdicts),
            "good": sum(v in ("strong", "moderate") for v in verdicts),
            "campaigns": len(campaigns),
            "in_campaigns": await session.scalar(
                select(func.count(func.distinct(CampaignProspect.target_id)))
                .join(Campaign, Campaign.id == CampaignProspect.campaign_id)
                .where(Campaign.round_id == round_id)
            ),
            "sending": sum(c.started_at is not None for c in campaigns),
        },
        "campaigns": [
            {"id": c.id, "name": c.name, "state": c.state, "started_at": json_safe(c.started_at)}
            for c in campaigns[:10]
        ],
    }


@router.post("/fundraising/rounds/{round_id}/find")
async def find_investors(
    round_id: int, payload: InvestorSearchIn, session: Session, caller: Caller
):
    """Search the web for investors, read each one's website, score and judge them."""
    await find(session, FundraisingRound, round_id)
    async with refusals():
        return await _begin(
            session, caller, WorkKind.FIND_INVESTORS, f"round:{round_id}", _search_brief(payload)
        )


class ChosenIn(In):
    target_ids: Annotated[list[int], Field(max_length=investors.MOST_FIRMS)] = []


@router.post("/fundraising/rounds/{round_id}/read")
async def read_investors(round_id: int, payload: ChosenIn, session: Session, caller: Caller):
    """Read investors already in the round. Without a choice, those not read lately."""
    await find(session, FundraisingRound, round_id)
    async with refusals():
        return await _begin(
            session, caller, WorkKind.READ_INVESTORS, f"round:{round_id}", payload.model_dump()
        )


@router.put("/fundraising/rounds/{round_id}/plan")
async def plan_investors(round_id: int, payload: InvestorPlanIn, session: Session, caller: Caller):
    """Repeat the search by itself, or stop repeating it."""
    await find(session, FundraisingRound, round_id)
    async with refusals():
        if payload.brief.websites or not payload.brief.search:
            raise FundingError("A repeating search has to search the web")
        plan = await plans.set_plan(
            session, caller, f"round:{round_id}", _search_brief(payload.brief),
            every_days=payload.every_days, is_on=payload.is_on,
        )  # fmt: skip
        await session.commit()
        await session.refresh(plan)
    return plans.plan_out(plan)


class RoundCampaignIn(LetterIn):
    target_ids: Annotated[list[int], Field(min_length=1, max_length=100)]
    name: Name | None = None
    daily_limit: DailyLimit = 10
    messages: Annotated[int, Field(ge=1, le=3)] = 3


@router.post("/fundraising/rounds/{round_id}/campaign", status_code=201)
async def campaign_from(round_id: int, payload: RoundCampaignIn, session: Session, caller: Caller):
    """A campaign draft with the chosen investors. Nobody is written to yet."""
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        campaign, left_out = await investors.make_campaign(
            session, caller, get_settings(), round_, **payload.model_dump()
        )
        await session.commit()
        await session.refresh(campaign)
    return campaign_out(campaign, left_out=left_out)


@router.get("/fundraising/investor-cards")
async def investor_cards(session: Session, round_id: int | None = None):
    """Investors with what is known, how they score, and how far we are with each."""
    query = (
        select(InvestorFirm, InvestorTarget)
        .outerjoin(
            InvestorTarget,
            (InvestorTarget.firm_id == InvestorFirm.id)
            & (InvestorTarget.round_id == (round_id or 0)),
        )
        .order_by(InvestorTarget.fit_score.desc().nulls_last(), InvestorFirm.name, InvestorFirm.id)
        .limit(500)
    )
    rows = list((await session.execute(query)).all())
    ids = [f.id for f, _ in rows]
    with_facts = set(
        await session.scalars(
            select(ResearchClaim.entity_id).where(
                ResearchClaim.entity_type == "firm", ResearchClaim.entity_id.in_(ids)
            )
        )
    )
    people = dict(
        (
            await session.execute(
                select(InvestorPerson.firm_id, func.count())
                .where(InvestorPerson.firm_id.in_(ids), InvestorPerson.work_email.is_not(None))
                .group_by(InvestorPerson.firm_id)
            )
        ).all()
    )
    campaigns: dict[int, dict[str, Any]] = {}
    for target_id, campaign in await session.execute(
        select(CampaignProspect.target_id, Campaign)
        .join(Campaign, Campaign.id == CampaignProspect.campaign_id)
        .where(CampaignProspect.target_id.in_([t.id for _, t in rows if t]))
        .order_by(Campaign.id)
    ):
        campaigns[target_id] = {"id": campaign.id, "name": campaign.name, "state": campaign.state}
    shown = []
    for firm, target in rows:
        published = firm.published or {}
        addresses, best = ranked(published.get("addresses") or [])
        facts = await known_facts(session, firm.id) if firm.id in with_facts else {}
        shown.append(
            json_safe(
                {
                    "firm_id": firm.id,
                    "name": firm.name,
                    "website": firm.website,
                    "kind": firm.investor_type,
                    "researched_at": firm.researched_at,
                    "research_note": firm.research_note,
                    "addresses": addresses,
                    "best_address": best,
                    "people": people.get(firm.id, 0),
                    "team": published.get("team") or [],
                    "cheque": published.get("cheque"),
                    "facts": {
                        name: {
                            "value": f.value, "verified": f.is_verified, "quote": f.excerpt,
                            "source_url": f.source_url,
                        }
                        for name, f in facts.items()
                    },
                    "target": out(target, is_terminal=target.is_terminal) if target else None,
                    "campaign": campaigns.get(target.id) if target else None,
                }
            )
        )  # fmt: skip
    return {"items": shown, "kinds": investors.KINDS}


@router.get("/fundraising/outreach")
async def outreach_overview(session: Session, caller: Caller, round_id: int | None = None):
    """Investor campaigns, what came back, and what waits for a person."""
    query = select(Campaign).where(Campaign.audience == Audience.INVESTORS)
    if round_id:
        query = query.where(Campaign.round_id == round_id)
    service = Campaigns(session, caller, get_settings())
    campaigns, totals = [], {"people": 0, "reached": 0, "replied": 0, "interested": 0, "met": 0}
    for item in await session.scalars(query.order_by(Campaign.id.desc()).limit(50)):
        results = await service.results(item)
        for name in totals:
            totals[name] += results.get(name) or 0
        campaigns.append(campaign_out(item, results=results, people=results["people"]))
    machine = (ReplyClass.BOUNCE, ReplyClass.OUT_OF_OFFICE)
    replies = await session.execute(
        select(InvestorActivity, InvestorFirm.name, InvestorPerson.full_name)
        .outerjoin(InvestorFirm, InvestorFirm.id == InvestorActivity.firm_id)
        .outerjoin(InvestorPerson, InvestorPerson.id == InvestorActivity.person_id)
        .where(
            InvestorActivity.reply_class.is_not(None), InvestorActivity.reply_class.not_in(machine)
        )
        .order_by(InvestorActivity.occurred_at.desc())
        .limit(20)
    )
    meetings = await session.execute(
        select(InvestorMeeting, InvestorFirm.name)
        .join(InvestorTarget, InvestorTarget.id == InvestorMeeting.target_id)
        .outerjoin(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
        .where(
            InvestorMeeting.starts_at >= utcnow(),
            InvestorMeeting.status != MeetingStatus.CANCELLED,
        )
        .order_by(InvestorMeeting.starts_at)
        .limit(20)
    )
    return {
        "gmail": _gmail(),
        "campaigns": campaigns,
        "waiting": sum(
            c["state"] in (CampaignState.DRAFT, CampaignState.PENDING_APPROVAL) for c in campaigns
        ),
        "totals": totals,
        "replies": [out(a, firm=firm, person=person) for a, firm, person in replies],
        "meetings": [out(m, firm=firm) for m, firm in meetings],
    }


# -- the round's written summary ------------------------------------------------------------------


class WriteIn(In):
    #: One section only. Without it, every section that is still empty.
    only: Annotated[str, Field(max_length=60)] | None = None
    #: What to change in that section.
    instruction: Annotated[str, Field(max_length=1000)] | None = None
    #: Write the AI's own sections afresh, for example after new facts were recorded.
    again: bool = False


class SectionIn(In):
    text: Annotated[str, Field(max_length=30_000)] | None


def _for_ai(sections: list[dict] | None, key: str | None) -> list[dict] | None:
    """Asking AI to change a section hands it over, whoever wrote it."""
    if not key:
        return sections
    if not any(s["key"] == key for s in sections or []):
        raise LookupError(f"No section {key}")
    return [{**s, "by": "ai"} if s["key"] == key else s for s in sections or []]


@router.post("/fundraising/rounds/{round_id}/pitch")
async def write_pitch(round_id: int, payload: WriteIn, session: Session, caller: Caller):
    """Have the round's summary written from the recorded facts."""
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        if payload.only:
            held = round_.pitch or {}
            round_.pitch = {**held, "sections": _for_ai(held.get("sections"), payload.only)}
        return await _begin(
            session, caller, WorkKind.WRITE_PITCH, f"pitch:{round_id}", payload.model_dump()
        )


@router.put("/fundraising/rounds/{round_id}/pitch/{key}")
async def edit_pitch(round_id: int, key: str, payload: SectionIn, session: Session, caller: Caller):
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        held = round_.pitch or {}
        round_.pitch = {
            **held, "sections": writing.edited(held.get("sections"), key, payload.text, caller)
        }  # fmt: skip
        record(session, caller, "round.summary_edited", "fundraising_round", round_id)
        await session.commit()
        await session.refresh(round_)
    return out(round_)


@router.get("/fundraising/rounds/{round_id}/pitch.pdf")
async def pitch_pdf(round_id: int, session: Session):
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        sections = (round_.pitch or {}).get("sections") or []
        if not sections:
            raise FundingError("Nothing is written yet")
        profile = await load_profile(session, get_settings())
        company = profile.value("legal_name", get_settings().company_name)
        gaps = "[" in writing.compose(sections)
        content = render(
            f"{company}: {round_.name}", [], sections, draft="NOT FINISHED" if gaps else None
        )
    return as_download(content, f"{round_.name} summary.pdf")


# -- grants ------------------------------------------------------------------------------------


class GrantSearchIn(SearchIn):
    #: Begin applications for the best ones and write their first text.
    prepare: bool = False


class GrantPlanIn(PlanIn):
    brief: GrantSearchIn


@router.get("/grants/autopilot")
async def grants_autopilot(session: Session):
    settings = get_settings()
    history = await latest(session, plans.GRANTS, 6)
    profile = await load_profile(session, settings)
    wanted = {
        "product": "What you are building",
        "stage": "Your stage",
        "trl": "Technology readiness level",
        "incorporated_on": "Date of incorporation",
        "state": "Your state",
        "dpiit_recognised": "DPIIT recognition, yes or no",
        "udyam_registered": "Udyam (MSME) registration, yes or no",
        "annual_revenue": "Revenue of last year",
        "prior_support": "Earlier grants, or none",
    }
    found = await session.scalar(
        select(func.count(Opportunity.id)).where(
            Opportunity.opportunity_type == OpportunityType.GRANT, Opportunity.is_active
        )
    )
    states = dict(
        (
            await session.execute(
                select(GrantApplication.state, func.count()).group_by(GrantApplication.state)
            )
        ).all()
    )
    return {
        "ai": await _ai(session),
        "work": work_out(history[0]) if history else None,
        "history": [work_out(w) for w in history[1:]],
        "plan": plans.plan_out(await plans.plan_of(session, plans.GRANTS)),
        "brief": grants.starting_brief(settings, profile),
        "most": grants.MOST_PROGRAMMES,
        "ready": [
            _check(key, profile.get(key) is not None, text, "#/company")
            for key, text in wanted.items()
        ],
        "counts": {
            "found": found,
            "read": await session.scalar(
                select(func.count(GrantDetail.opportunity_id))
                .join(Opportunity, Opportunity.id == GrantDetail.opportunity_id)
                .where(GrantDetail.fit.is_not(None), Opportunity.is_active)
            ),
            "preparing": states.get(GrantState.PREPARING, 0),
            "approval": states.get(GrantState.PENDING_APPROVAL, 0),
            "submitted": states.get(GrantState.SUBMITTED, 0)
            + states.get(GrantState.CLARIFICATION, 0),
            "awarded": states.get(GrantState.AWARDED, 0),
        },
    }


@router.post("/grants/find")
async def find_grants(payload: GrantSearchIn, session: Session, caller: Caller):
    """Search the web for programmes, read the funders' pages, and weigh them."""
    async with refusals():
        return await _begin(
            session, caller, WorkKind.FIND_GRANTS, plans.GRANTS, _search_brief(payload)
        )


class ProgrammesIn(In):
    ids: Annotated[list[int], Field(max_length=grants.MOST_PROGRAMMES)] = []


@router.post("/grants/read")
async def read_grants(payload: ProgrammesIn, session: Session, caller: Caller):
    """Read recorded programmes with AI. Without a choice, those it has not read yet."""
    async with refusals():
        return await _begin(
            session, caller, WorkKind.READ_GRANTS, plans.GRANTS, payload.model_dump()
        )


@router.put("/grants/plan")
async def plan_grants(payload: GrantPlanIn, session: Session, caller: Caller):
    async with refusals():
        if payload.brief.websites or not payload.brief.search:
            raise FundingError("A repeating search has to search the web")
        plan = await plans.set_plan(
            session, caller, plans.GRANTS, _search_brief(payload.brief),
            every_days=payload.every_days, is_on=payload.is_on,
        )  # fmt: skip
        await session.commit()
        await session.refresh(plan)
    return plans.plan_out(plan)


# -- writing an application ------------------------------------------------------------------------


async def _preparing(session, caller, application_id: int) -> tuple[Applications, GrantApplication]:
    service = Applications(session, caller, get_settings())
    item = await service.get(application_id)
    service._preparing(item)
    return service, item


@router.get("/grants/applications/{application_id}/writing")
async def application_writing(application_id: int, session: Session):
    """The sections, the last check, and how far AI has come."""
    item = await find(session, GrantApplication, application_id)
    detail = await session.get(GrantDetail, item.opportunity_id) if item.opportunity_id else None
    work = (await latest(session, f"application:{application_id}") or [None])[0]
    review = item.review or {}
    return {
        "ai": await _ai(session),
        "work": work_out(work),
        "sections": [
            {**s, "count": writing.count_words(s.get("text") or ""), "over": writing.over_limit(s)}
            for s in item.sections or []
        ],
        "criteria": ((detail.asks if detail else None) or {}).get("criteria") or [],
        "review": review or None,
        "is_checked": bool(review) and review.get("of") == writing.mark_of(item.draft),
    }


@router.post("/grants/applications/{application_id}/write")
async def write_application(
    application_id: int, payload: WriteIn, session: Session, caller: Caller
):
    """Have the empty sections written from recorded facts, then checked and improved."""
    async with refusals():
        _, item = await _preparing(session, caller, application_id)
        if payload.only:
            item.sections = _for_ai(item.sections, payload.only)
        return await _begin(
            session, caller, WorkKind.WRITE_APPLICATION, f"application:{application_id}",
            payload.model_dump(),
        )  # fmt: skip


@router.put("/grants/applications/{application_id}/sections/{key}")
async def edit_section(
    application_id: int, key: str, payload: SectionIn, session: Session, caller: Caller
):
    async with refusals():
        _, item = await _preparing(session, caller, application_id)
        item.sections = writing.edited(item.sections, key, payload.text, caller)
        item.draft = writing.compose(item.sections)
        record(session, caller, "grant.section_edited", "grant_application", item.id)
        await session.commit()
    return await application_writing(application_id, session)


class AcceptIn(In):
    requirement_ids: Annotated[list[int], Field(min_length=1, max_length=100)]


@router.post("/grants/applications/{application_id}/evidence")
async def accept_evidence(application_id: int, payload: AcceptIn, session: Session, caller: Caller):
    """Use suggested facts as evidence. The person who accepts them is on record."""
    async with refusals():
        service, item = await _preparing(session, caller, application_id)
        held = {e["requirement_id"]: e for e in (item.review or {}).get("evidence") or []}
        for requirement_id in payload.requirement_ids:
            if requirement_id not in held:
                raise LookupError(f"Nothing is suggested for condition {requirement_id}")
            found = held[requirement_id]
            await service.meet(item, requirement_id, f"{found['fact']} (from {found['from']})")
        left = [e for i, e in held.items() if i not in payload.requirement_ids]
        item.review = {**item.review, "evidence": left}
        await session.commit()
    return await application_writing(application_id, session)


@router.get("/grants/applications/{application_id}/pack.pdf")
async def application_pdf(application_id: int, session: Session, caller: Caller):
    """The whole application to read or upload: text, budget and conditions."""
    async with refusals():
        service = Applications(session, caller, get_settings())
        item = await service.get(application_id)
        if not (item.draft or "").strip():
            raise FundingError("Nothing is written yet")
        sections = item.sections or [{"title": "Application", "text": item.draft}]
        profile = await load_profile(session, get_settings())
        content = render(
            item.programme,
            [
                ("Applicant", profile.value("legal_name", get_settings().company_name)),
                ("Funder", item.funder),
                (
                    "Requested",
                    (
                        f"{item.currency} {item.amount_requested:,.2f}"
                        if item.amount_requested
                        else ""
                    ),
                ),
            ],
            sections,
            draft="DRAFT" if item.state == GrantState.PREPARING else None,
            tables=[
                (
                    "Budget",
                    [["Category", f"Amount ({item.currency})"]]
                    + [[b.category, f"{b.amount:,.2f}"] for b in item.budget],
                ),
                (
                    "Conditions",
                    [["Condition", "How it is met"]]
                    + [[r.text, r.evidence or "Not shown yet"] for r in item.checklist],
                ),
            ],
        )
    return as_download(content, f"{item.programme[:80]}.pdf")
