"""Email campaigns and the do-not-contact list, for sales and fundraising.

Each route checks the permission of the campaign's own audience, so a sales
person cannot read or change an investor campaign.
"""

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field
from sqlalchemy import func, select

from src.config.constants import SuppressionScope, SuppressionSource
from src.config.settings import get_settings
from src.core.audit import record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, Offset, find, out, page, refusals, sent
from src.dashboard.backend.routers.core import approval_out
from src.database.models import Suppression
from src.outreach.campaigns import AREA, FIELDS, PRESETS, Campaigns
from src.outreach.models import Audience, Campaign, CampaignRecipient, SendingMode
from src.outreach.policy import AREAS, Policies, policy_for
from src.outreach.sending import SendControls

router = APIRouter(prefix="/api", tags=["campaigns"])

Name = Annotated[str, Field(min_length=1, max_length=200)]
Reason = Annotated[str, Field(min_length=3, max_length=2000)]


class StepIn(In):
    wait_days: Annotated[int, Field(ge=0, le=90)] = 5
    subject: Annotated[str, Field(max_length=400)] | None = None
    body: Annotated[str, Field(min_length=1, max_length=20_000)]


Steps = Annotated[list[StepIn], Field(min_length=1, max_length=10)]
DailyLimit = Annotated[int, Field(ge=1, le=50)]


class Enrolment(In):
    then_nurture: bool = False
    #: Add people by itself while they meet these. Needs controlled sending.
    auto_enrol: bool = False
    enrol_stages: Annotated[list[str], Field(max_length=20)] | None = None
    #: Segment ids for customers; kinds of investor for investors.
    enrol_kinds: Annotated[list[int | str], Field(max_length=50)] | None = None
    enrol_min_score: Annotated[int, Field(ge=0, le=100)] | None = None
    enrol_limit: Annotated[int, Field(ge=1, le=500)] | None = None
    enrol_until: date | None = None


class CampaignIn(Enrolment):
    name: Name
    audience: Audience
    round_id: int | None = None
    sender_name: Name
    daily_limit: DailyLimit = 20
    steps: Steps


class CampaignPatch(Enrolment):
    name: Name | None = None
    sender_name: Name | None = None
    daily_limit: DailyLimit | None = None
    steps: Steps | None = None


class ChosenIn(In):
    person_id: int
    #: Their lead, or their place in the round.
    about_id: int


class PeopleIn(In):
    people: Annotated[list[ChosenIn], Field(min_length=1, max_length=500)]


class NoteIn(In):
    note: Annotated[str, Field(max_length=1000)]


class ReasonIn(In):
    reason: Reason


def campaign_out(item: Campaign, **extra: Any) -> dict[str, Any]:
    return out(item, steps=[out(s) for s in item.steps], **extra)


async def _campaign(session, caller, campaign_id: int, level: str = "read"):
    """The campaign, as long as the caller may see it at all."""
    item = await session.get(Campaign, campaign_id)
    # One the caller may not see is reported the same way as one that does not exist.
    if item is None or not caller.can(f"{AREA[item.audience]}.read"):
        raise HTTPException(status_code=404, detail=f"No campaign {campaign_id}")
    service = Campaigns(session, caller, get_settings())
    service.require(item.audience, level)
    return service, item


async def _locked(session, caller, campaign_id: int, level: str = "write"):
    """The same, held so that it cannot be sent and stopped at once."""
    await session.execute(select(Campaign.id).where(Campaign.id == campaign_id).with_for_update())
    return await _campaign(session, caller, campaign_id, level)


async def _recipient(session, item: Campaign, recipient_id: int) -> CampaignRecipient:
    recipient = await session.get(CampaignRecipient, recipient_id)
    if recipient is None or recipient.campaign_id != item.id:
        raise HTTPException(status_code=404, detail=f"No recipient {recipient_id}")
    return recipient


@router.get("/campaigns/templates")
async def templates(caller: Caller):
    """Starting texts, and the fields each audience's text can use."""
    return {
        audience.value: {"fields": FIELDS[audience], "templates": PRESETS[audience]}
        for audience in Audience
        if caller.can(f"{AREA[audience]}.read")
    }


@router.get("/campaigns")
async def list_campaigns(session: Session, caller: Caller):
    mine = [a for a in Audience if caller.can(f"{AREA[a]}.read")]
    counts = dict(
        (
            await session.execute(
                select(CampaignRecipient.campaign_id, func.count()).group_by(
                    CampaignRecipient.campaign_id
                )
            )
        ).all()
    )
    rows = await session.scalars(
        select(Campaign).where(Campaign.audience.in_(mine)).order_by(Campaign.id.desc())
    )
    service = Campaigns(session, caller, get_settings())
    return {
        "items": [
            campaign_out(
                c,
                people=counts.get(c.id, 0),
                results=await service.results(c) if c.started_at else None,
            )
            for c in rows
        ]
    }


@router.post("/campaigns", status_code=201)
async def add_campaign(payload: CampaignIn, session: Session, caller: Caller):
    values = payload.model_dump()
    async with refusals():
        item = await Campaigns(session, caller, get_settings()).create(
            steps=values.pop("steps"), **values
        )
        await session.commit()
        await session.refresh(item)
    return campaign_out(item)


@router.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: int, session: Session, caller: Caller):
    """The campaign, each person with their exact messages, and the results."""
    service, item = await _campaign(session, caller, campaign_id)
    return campaign_out(
        item, people=await service.preview(item), results=await service.results(item)
    )


@router.patch("/campaigns/{campaign_id}")
async def change_campaign(
    campaign_id: int, payload: CampaignPatch, session: Session, caller: Caller
):
    service, item = await _locked(session, caller, campaign_id)
    values = sent(
        payload, "name", "sender_name", "daily_limit", "steps", "then_nurture", "auto_enrol"
    )
    steps = values.pop("steps", None)
    async with refusals():
        await service.update(item, values, steps)
        await session.commit()
        await session.refresh(item)
    return campaign_out(item)


@router.get("/campaigns/{campaign_id}/candidates")
async def candidates(
    campaign_id: int,
    session: Session,
    caller: Caller,
    stage: Annotated[list[str] | None, Query()] = None,
    segment_id: int | None = None,
):
    """Who could be added, and what stands in the way for the others."""
    service, item = await _campaign(session, caller, campaign_id)
    known = {s.value for s in service.stages(item.audience)}
    if stage and not set(stage) <= known:
        raise HTTPException(status_code=422, detail=f"Stages are: {', '.join(sorted(known))}")
    return {"items": await service.candidates(item, stages=stage, segment_id=segment_id)}


@router.post("/campaigns/{campaign_id}/people", status_code=201)
async def add_people(campaign_id: int, payload: PeopleIn, session: Session, caller: Caller):
    service, item = await _locked(session, caller, campaign_id)
    async with refusals():
        added = await service.add_people(item, [(p.person_id, p.about_id) for p in payload.people])
        await session.commit()
    return {"added": added}


@router.delete("/campaigns/{campaign_id}/people/{recipient_id}", status_code=204)
async def remove_person(campaign_id: int, recipient_id: int, session: Session, caller: Caller):
    service, item = await _locked(session, caller, campaign_id)
    recipient = await _recipient(session, item, recipient_id)
    async with refusals():
        await service.remove(item, recipient)
        await session.commit()


@router.put("/campaigns/{campaign_id}/people/{recipient_id}/note")
async def set_note(
    campaign_id: int, recipient_id: int, payload: NoteIn, session: Session, caller: Caller
):
    service, item = await _locked(session, caller, campaign_id)
    recipient = await _recipient(session, item, recipient_id)
    async with refusals():
        await service.set_note(item, recipient, payload.note)
        await session.commit()
        await session.refresh(recipient)
    return out(recipient)


@router.post("/campaigns/{campaign_id}/people/{recipient_id}/suggest-note")
async def suggest_note(campaign_id: int, recipient_id: int, session: Session, caller: Caller):
    """One sentence from the language model, using recorded facts only."""
    from src.ai_engine.agents.providers import get_default_model

    service, item = await _campaign(session, caller, campaign_id, "write")
    recipient = await _recipient(session, item, recipient_id)
    async with refusals():
        await service.suggest_note(item, recipient, get_default_model())
        await session.commit()
        await session.refresh(recipient)
    return out(recipient)


@router.post("/campaigns/{campaign_id}/submit")
async def submit(campaign_id: int, session: Session, caller: Caller):
    """Write out every message and ask for approval of exactly those."""
    service, item = await _locked(session, caller, campaign_id)
    async with refusals():
        request = await service.submit(item)
        await session.commit()
    return approval_out(request, caller)


async def _act(session, caller, campaign_id: int, act: str, *args: Any) -> dict[str, Any]:
    service, item = await _locked(session, caller, campaign_id)
    async with refusals():
        await getattr(service, act)(item, *args)
        await session.commit()
        await session.refresh(item)
    return campaign_out(item)


@router.post("/campaigns/{campaign_id}/reopen")
async def reopen(campaign_id: int, session: Session, caller: Caller):
    return await _act(session, caller, campaign_id, "reopen")


@router.post("/campaigns/{campaign_id}/start")
async def start(campaign_id: int, session: Session, caller: Caller):
    """Begin an approved campaign. The worker sends a few messages each day."""
    return await _act(session, caller, campaign_id, "start")


@router.post("/campaigns/{campaign_id}/pause")
async def pause(campaign_id: int, payload: ReasonIn, session: Session, caller: Caller):
    return await _act(session, caller, campaign_id, "pause", payload.reason)


@router.post("/campaigns/{campaign_id}/resume")
async def resume(campaign_id: int, session: Session, caller: Caller):
    return await _act(session, caller, campaign_id, "resume")


@router.post("/campaigns/{campaign_id}/cancel")
async def cancel(campaign_id: int, payload: ReasonIn, session: Session, caller: Caller):
    return await _act(session, caller, campaign_id, "cancel", payload.reason)


# -- how far sending may go by itself -------------------------------------------------

Area = Literal["fundraising", "sales"]


class ModeIn(In):
    mode: SendingMode
    reason: Reason
    #: Only for controlled sending: how many people campaigns may add in a day.
    new_people_a_day: Annotated[int, Field(ge=1, le=25)] = 5


class EnactIn(In):
    new_people_a_day: Annotated[int, Field(ge=1, le=25)] = 5


@router.get("/sending-modes")
async def sending_modes(session: Session, caller: Caller):
    """Draft only, approval of every message (the default) or controlled, for each side."""
    shown = []
    for area in AREAS:
        if caller.can(f"{area}.read"):
            policy = await policy_for(session, area)
            shown.append(out(policy))
    return {"items": shown}


@router.post("/sending-modes/{area}")
async def set_sending_mode(area: Area, payload: ModeIn, session: Session, caller: Caller):
    """Change the mode. Controlled sending first needs someone else's approval."""
    async with refusals():
        policy, request = await Policies(session, caller).set(area, **payload.model_dump())
        await session.commit()
    return out(policy, approval=approval_out(request, caller) if request else None)


@router.post("/sending-modes/{area}/enact")
async def enact_sending_mode(area: Area, payload: EnactIn, session: Session, caller: Caller):
    """Turn on controlled sending, now that it has been approved."""
    async with refusals():
        policy = await Policies(session, caller).enact(area, payload.new_people_a_day)
        await session.commit()
    return out(policy)


# -- do not contact ------------------------------------------------------------------


class SuppressionIn(In):
    scope: SuppressionScope
    value: Annotated[str, Field(min_length=1, max_length=500)]
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


def _outreach_staff(caller, level: str) -> None:
    if not any(caller.can(f"{area}.{level}") for area in AREA.values()):
        raise HTTPException(status_code=403, detail="Needs sales or fundraising access")


@router.get("/suppressions")
async def list_suppressions(
    session: Session, caller: Caller, limit: Limit = 200, offset: Offset = 0
):
    _outreach_staff(caller, "read")
    query = select(Suppression).where(Suppression.active.is_(True))
    total, rows = await page(session, query, [Suppression.id.desc()], limit, offset)
    return {"total": total, "items": [out(r) for r in rows]}


@router.post("/suppressions", status_code=201)
async def add_suppression(payload: SuppressionIn, session: Session, caller: Caller):
    """Never write to this address, domain, person or firm again."""
    _outreach_staff(caller, "write")
    item = await SendControls(session).add_suppression(
        **payload.model_dump(), source=SuppressionSource.FOUNDER
    )
    record(session, caller, "suppression.added", "suppression", item.id, reason=payload.reason)
    await session.commit()
    await session.refresh(item)
    return out(item)


@router.post("/suppressions/{suppression_id}/lift")
async def lift_suppression(
    suppression_id: int, payload: ReasonIn, session: Session, caller: Caller
):
    """Allow contact again. Refused for someone who opted out themselves."""
    _outreach_staff(caller, "approve")
    item = await find(session, Suppression, suppression_id)
    if item.source == SuppressionSource.UNSUBSCRIBE:
        raise HTTPException(
            status_code=409,
            detail="They asked not to be contacted. Only they can change that, by writing to us.",
        )
    item.active = False
    record(session, caller, "suppression.lifted", "suppression", item.id, reason=payload.reason)
    await session.commit()
    await session.refresh(item)
    return out(item)
