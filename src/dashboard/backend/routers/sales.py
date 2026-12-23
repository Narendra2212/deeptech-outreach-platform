"""B2B sales API."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import HTMLResponse
from pydantic import Field, create_model
from sqlalchemy import or_, select

from src.config.settings import get_settings
from src.core.audit import apply_changes, json_safe, record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Limit,
    Money,
    Offset,
    Percent,
    Short,
    SourceIn,
    Text,
    find,
    mailbox,
    messages_out,
    out,
    page,
    patch_of,
    refusals,
    search_provider,
    sender_name,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.database.models import InvestorMeeting, OutreachMessage
from src.database.types import utcnow
from src.outreach.people import opt_out
from src.outreach.replies import address_from_token
from src.sales import documents, outreach, tenders
from src.sales.enums import (
    AccountKind,
    ActivityKind,
    BuyingRole,
    CanMeet,
    Criterion,
    DocumentKind,
    Feasibility,
    LawfulBasis,
    LeadStage,
    OpportunityStage,
    OrderState,
    ReplyClass,
    RequirementKind,
    SiteOutcome,
    TenderState,
)
from src.sales.errors import SalesError
from src.sales.leadgen import LeadFinder
from src.sales.models import (
    AccountFinding,
    CompanyCapability,
    CustomerOrder,
    CustomerRequirement,
    Product,
    ProductClaim,
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesDocument,
    SalesLead,
    SalesOpportunity,
    SalesSegment,
    SiteAssessment,
    Tender,
    TenderRequirement,
)
from src.sales.pipeline import Pipeline
from src.sales.sites import Sites

router = APIRouter(prefix="/api/sales", tags=["sales"])
public_router = APIRouter(prefix="/api/public", tags=["public"])


# -- segments and qualification ------------------------------------------------


class SegmentIn(In):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    application: Short
    search_terms: Annotated[list[Short], Field(min_length=1, max_length=20)]
    geographies: Annotated[list[Short], Field(min_length=1, max_length=50)]
    is_active: bool = True


@router.get("/segments")
async def list_segments(session: Session):
    rows = await session.scalars(select(SalesSegment).order_by(SalesSegment.name))
    return {"items": [out(r) for r in rows]}


@router.post("/segments", status_code=201)
async def add_segment(payload: SegmentIn, session: Session, caller: Caller):
    async with refusals():
        segment = SalesSegment(**payload.model_dump())
        session.add(segment)
        await session.flush()
        record(session, caller, "segment.created", "sales_segment", segment.id)
        await session.commit()
    return out(segment)


@router.post("/segments/{segment_id}/discover")
async def discover(segment_id: int, session: Session, caller: Caller):
    """Search the web for organisations in this segment."""
    segment = await find(session, SalesSegment, segment_id)
    async with refusals():
        result = await Pipeline(session, caller).discover(segment, search_provider())
        await session.commit()
    return result


class StartersIn(In):
    geographies: Annotated[list[Short], Field(min_length=1, max_length=50)]


@router.post("/segments/starters", status_code=201)
async def add_starters(payload: StartersIn, session: Session, caller: Caller):
    """Add the ready-made industrial segments that are not there yet."""
    made = await LeadFinder(session, caller).add_starters(payload.geographies)
    await session.commit()
    return {"items": [out(s) for s in made]}


SegmentPatch = patch_of(SegmentIn)


@router.patch("/segments/{segment_id}")
async def change_segment(
    segment_id: int, payload: SegmentPatch, session: Session, caller: Caller  # type: ignore
):
    segment = await find(session, SalesSegment, segment_id)
    async with refusals():
        changes = apply_changes(
            segment,
            sent(payload, "name", "application", "search_terms", "geographies", "is_active"),
        )
        await session.flush()
        record(session, caller, "segment.saved", "sales_segment", segment.id, changes)
        await session.commit()
        await session.refresh(segment)
    return out(segment)


@router.get("/qualification")
async def get_weights(session: Session, caller: Caller):
    return {"weights": await Pipeline(session, caller).weights()}


@router.put("/qualification")
async def set_weights(
    payload: dict[Criterion, Annotated[int, Field(ge=0, le=100)]], session: Session, caller: Caller
):
    caller.require("sales.approve")
    async with refusals():
        weights = await Pipeline(session, caller).set_weights(payload)
        await session.commit()
    return {"weights": weights}


# -- accounts and contacts -------------------------------------------------------


class AccountIn(SourceIn):
    name: Short
    domain: Annotated[str, Field(max_length=300)] | None = None
    parent_id: int | None = None
    kind: AccountKind = AccountKind.PROSPECT
    segment_id: int | None = None
    industry: Short | None = None
    country: Annotated[str, Field(max_length=100)] | None = None
    region: Annotated[str, Field(max_length=100)] | None = None
    city: Annotated[str, Field(max_length=100)] | None = None
    gstin: Annotated[str, Field(pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")] | None = (
        None
    )
    owner_id: int | None = None
    notes: Text | None = None


class NewAccountIn(AccountIn):
    allow_similar: bool = False


class ContactIn(SourceIn):
    full_name: Annotated[str, Field(min_length=1, max_length=200)]
    title: Annotated[str, Field(max_length=200)] | None = None
    department: Annotated[str, Field(max_length=200)] | None = None
    buying_role: BuyingRole = BuyingRole.UNKNOWN
    email: Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=300)] | None = (
        None
    )
    phone: Annotated[str, Field(max_length=40)] | None = None
    linkedin_url: Annotated[str, Field(pattern=r"^https?://", max_length=500)] | None = None
    lawful_basis: LawfulBasis = LawfulBasis.NONE
    lawful_basis_note: Text | None = None


AccountPatch = patch_of(AccountIn)
ContactPatch = patch_of(ContactIn)


@router.get("/accounts")
async def list_accounts(
    session: Session,
    q: Annotated[str | None, Query(max_length=200)] = None,
    kind: AccountKind | None = None,
    archived: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = select(SalesAccount).where(SalesAccount.is_archived.is_(archived))
    if q:
        query = query.where(SalesAccount.name.icontains(q, autoescape=True))
    if kind:
        query = query.where(SalesAccount.kind == kind)
    total, rows = await page(session, query, [SalesAccount.name], limit, offset)
    return {"total": total, "items": [out(r) for r in rows]}


@router.post("/accounts", status_code=201)
async def add_account(payload: NewAccountIn, session: Session, caller: Caller):
    async with refusals():
        account = await Pipeline(session, caller).create_account(**payload.model_dump())
        await session.commit()
    return out(account)


@router.get("/accounts/{account_id}")
async def get_account(account_id: int, session: Session):
    """An account with everything hanging off it."""
    account = await find(session, SalesAccount, account_id)

    async def related(model, *order, limit=200):
        rows = await session.scalars(
            select(model).where(model.account_id == account_id).order_by(*order).limit(limit)
        )
        return [out(r) for r in rows.unique()]

    children = await session.scalars(
        select(SalesAccount).where(SalesAccount.parent_id == account_id)
    )
    return out(
        account,
        children=[{"id": c.id, "name": c.name} for c in children],
        contacts=await related(SalesContact, SalesContact.full_name),
        findings=await related(AccountFinding, AccountFinding.kind, AccountFinding.value),
        leads=await related(SalesLead, SalesLead.id.desc()),
        opportunities=await related(SalesOpportunity, SalesOpportunity.id.desc()),
        orders=await related(CustomerOrder, CustomerOrder.id.desc()),
        activities=await related(SalesActivity, SalesActivity.occurred_at.desc()),
    )


@router.patch("/accounts/{account_id}")
async def change_account(
    account_id: int, payload: AccountPatch, session: Session, caller: Caller  # type: ignore
):
    account = await find(session, SalesAccount, account_id)
    async with refusals():
        await Pipeline(session, caller).update_account(
            account, sent(payload, "name", "kind", "confidence")
        )
        await session.commit()
    return out(account)


@router.post("/accounts/{account_id}/contacts", status_code=201)
async def add_contact(account_id: int, payload: ContactIn, session: Session, caller: Caller):
    await find(session, SalesAccount, account_id)
    async with refusals():
        contact = await Pipeline(session, caller).save_contact(
            None, payload.model_dump() | {"account_id": account_id}
        )
        await session.commit()
    return out(contact)


@router.patch("/contacts/{contact_id}")
async def change_contact(
    contact_id: int, payload: ContactPatch, session: Session, caller: Caller  # type: ignore
):
    contact = await find(session, SalesContact, contact_id)
    async with refusals():
        await Pipeline(session, caller).save_contact(
            contact, sent(payload, "full_name", "buying_role", "lawful_basis", "confidence")
        )
        await session.commit()
    return out(contact)


@router.post("/accounts/{account_id}/research")
async def research_account(account_id: int, session: Session, caller: Caller):
    """Read the organisation's own website for published contacts and tenders."""
    account = await find(session, SalesAccount, account_id)
    async with refusals():
        result = await LeadFinder(session, caller).research(account)
        await session.commit()
    return result


class UseEmailIn(In):
    full_name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    title: Annotated[str, Field(max_length=200)] | None = None


@router.post("/findings/{finding_id}/contact", status_code=201)
async def use_email(finding_id: int, payload: UseEmailIn, session: Session, caller: Caller):
    """Make a contact from an address the organisation publishes."""
    finding = await find(session, AccountFinding, finding_id)
    async with refusals():
        contact = await LeadFinder(session, caller).use_email(finding, **payload.model_dump())
        await session.commit()
        await session.refresh(contact)
    return out(contact)


@router.post("/findings/{finding_id}/dismiss")
async def dismiss_finding(finding_id: int, session: Session, caller: Caller):
    finding = await find(session, AccountFinding, finding_id)
    finding.is_dismissed = True
    record(session, caller, "finding.dismissed", "sales_account", finding.account_id)
    await session.commit()
    return {"id": finding_id, "is_dismissed": True}


class BasisIn(In):
    contact_ids: Annotated[list[int], Field(min_length=1, max_length=500)]
    note: Annotated[str, Field(min_length=10, max_length=2000)]


@router.post("/contacts/confirm-basis")
async def confirm_basis(payload: BasisIn, session: Session, caller: Caller):
    """Confirm that these addresses are published for business enquiries."""
    async with refusals():
        result = await LeadFinder(session, caller).confirm_basis(payload.contact_ids, payload.note)
        await session.commit()
    return result


class ActivityIn(In):
    kind: ActivityKind
    summary: Annotated[str, Field(min_length=1, max_length=20_000)]
    contact_id: int | None = None
    lead_id: int | None = None
    opportunity_id: int | None = None


@router.post("/accounts/{account_id}/activities", status_code=201)
async def add_activity(account_id: int, payload: ActivityIn, session: Session, caller: Caller):
    await find(session, SalesAccount, account_id)
    if payload.kind in (
        ActivityKind.EMAIL_SENT,
        ActivityKind.EMAIL_REPLY,
        ActivityKind.STAGE_CHANGE,
    ):
        raise HTTPException(status_code=422, detail=f"{payload.kind} is recorded by the system")
    for model, item_id in (
        (SalesContact, payload.contact_id),
        (SalesLead, payload.lead_id),
        (SalesOpportunity, payload.opportunity_id),
    ):
        if item_id and (await find(session, model, item_id)).account_id != account_id:
            raise HTTPException(status_code=422, detail="That belongs to a different account")
    values = payload.model_dump()
    activity = Pipeline(session, caller).log(
        account_id, values.pop("kind"), values.pop("summary"), **values
    )
    await session.commit()
    return out(activity)


class ImportIn(In):
    filename: Annotated[str, Field(min_length=1, max_length=140)]
    content: Annotated[str, Field(max_length=2_000_000)]
    commit: bool = False


@router.post("/imports/accounts")
async def import_accounts(payload: ImportIn, session: Session, caller: Caller):
    """Preview a CSV of accounts, or with ``commit`` create its valid rows."""
    async with refusals():
        result = await Pipeline(session, caller).import_accounts(
            payload.content, source=payload.filename, commit=payload.commit
        )
        await session.commit()
    return result


@router.post("/imports/{import_id}/undo")
async def undo_import(import_id: int, session: Session, caller: Caller):
    async with refusals():
        result = await Pipeline(session, caller).undo_import(import_id)
        await session.commit()
    return result


# -- leads -----------------------------------------------------------------------


class LeadIn(SourceIn):
    title: Short
    use_case: Text | None = None
    owner_id: int | None = None
    estimated_value: Money | None = None
    confirmed_budget: Money | None = None
    budget_evidence: Text | None = None
    currency: Currency = "INR"
    next_follow_up_on: date | None = None


class NewLeadIn(LeadIn):
    account_id: int


LeadPatch = patch_of(LeadIn)


class StageIn(In):
    stage: LeadStage
    reason: Text | None = None


class AssessmentIn(In):
    criterion: Criterion
    rating: Annotated[int, Field(ge=0, le=5)]
    basis: Annotated[str, Field(min_length=1, max_length=5000)]


def lead_out(lead: SalesLead) -> dict[str, Any]:
    return out(
        lead,
        account_name=lead.account.name,
        assessments=[out(a) for a in lead.assessments],
    )


@router.get("/leads")
async def list_leads(
    session: Session, stage: LeadStage | None = None, limit: Limit = 100, offset: Offset = 0
):
    query = select(SalesLead).join(SalesAccount).where(SalesAccount.is_archived.is_(False))
    if stage:
        query = query.where(SalesLead.stage == stage)
    order = [SalesLead.score.desc().nulls_last(), SalesLead.id.desc()]
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [lead_out(r) for r in rows]}


@router.post("/leads", status_code=201)
async def add_lead(payload: NewLeadIn, session: Session, caller: Caller):
    await find(session, SalesAccount, payload.account_id)
    async with refusals():
        lead = await Pipeline(session, caller).create_lead(**payload.model_dump())
        await session.commit()
    return lead_out(await _fresh(session, lead))


async def _fresh(session, item):
    """Reload with relationships, which a new or changed row does not have."""
    await session.refresh(item)
    return item


@router.get("/leads/{lead_id}")
async def get_lead(lead_id: int, session: Session):
    return lead_out(await find(session, SalesLead, lead_id))


@router.patch("/leads/{lead_id}")
async def change_lead(
    lead_id: int, payload: LeadPatch, session: Session, caller: Caller  # type: ignore
):
    lead = await find(session, SalesLead, lead_id)
    async with refusals():
        await Pipeline(session, caller).update_lead(
            lead, sent(payload, "title", "currency", "confidence")
        )
        await session.commit()
    return lead_out(lead)


@router.post("/leads/{lead_id}/assessments")
async def assess_lead(lead_id: int, payload: AssessmentIn, session: Session, caller: Caller):
    lead = await find(session, SalesLead, lead_id)
    async with refusals():
        await Pipeline(session, caller).assess(lead, **payload.model_dump())
        await session.commit()
    return lead_out(lead)


@router.post("/leads/{lead_id}/stage")
async def move_lead(lead_id: int, payload: StageIn, session: Session, caller: Caller):
    lead = await find(session, SalesLead, lead_id)
    async with refusals():
        await Pipeline(session, caller).move_lead(lead, payload.stage, payload.reason)
        await session.commit()
    return lead_out(lead)


@router.post("/leads/{lead_id}/convert", status_code=201)
async def convert_lead(lead_id: int, session: Session, caller: Caller):
    lead = await session.scalar(
        select(SalesLead).where(SalesLead.id == lead_id).with_for_update(of=SalesLead)
    )
    if lead is None:
        raise HTTPException(status_code=404, detail=f"No lead {lead_id}")
    async with refusals():
        opportunity = await Pipeline(session, caller).convert(lead)
        await session.commit()
    return opportunity_out(await _fresh(session, opportunity))


# -- opportunities -----------------------------------------------------------------


class OpportunityIn(In):
    name: Short
    owner_id: int | None = None
    expected_value: Money | None = None
    probability: Annotated[int, Field(ge=0, le=100)] = 10
    expected_close_on: date | None = None
    requirements: Text | None = None
    competitors: Text | None = None
    pilot_requirements: Text | None = None
    site_survey: Text | None = None
    feasibility: Feasibility = Feasibility.NOT_ASSESSED
    feasibility_note: Text | None = None


class OpportunityPatchBase(In):
    #: The version the caller was looking at.
    version: int


OpportunityPatch = create_model(
    "OpportunityPatch", __base__=(patch_of(OpportunityIn), OpportunityPatchBase)
)


class OpportunityStageIn(In):
    stage: OpportunityStage
    reason: Text | None = None


def opportunity_out(item: SalesOpportunity) -> dict[str, Any]:
    return out(item, account_name=item.account.name)


@router.get("/opportunities")
async def list_opportunities(
    session: Session,
    stage: OpportunityStage | None = None,
    limit: Limit = 200,
    offset: Offset = 0,
):
    query = select(SalesOpportunity)
    if stage:
        query = query.where(SalesOpportunity.stage == stage)
    order = [SalesOpportunity.expected_close_on.asc().nulls_last(), SalesOpportunity.id]
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [opportunity_out(r) for r in rows]}


@router.get("/forecast")
async def forecast(session: Session, caller: Caller):
    return {"stages": await Pipeline(session, caller).forecast()}


@router.get("/opportunities/{opportunity_id}")
async def get_opportunity(opportunity_id: int, session: Session):
    item = await find(session, SalesOpportunity, opportunity_id)
    docs = await session.scalars(
        select(SalesDocument)
        .where(SalesDocument.opportunity_id == opportunity_id)
        .order_by(SalesDocument.id.desc())
    )

    async def mine(model):
        # What was recorded while this was still a lead belongs to it too.
        about = model.opportunity_id == opportunity_id
        if hasattr(model, "lead_id") and item.lead_id:
            about = or_(about, model.lead_id == item.lead_id)
        rows = await session.scalars(select(model).where(about).order_by(model.id.desc()))
        return [out(r) for r in rows]

    return opportunity_out(item) | {
        "documents": [document_out(d) for d in docs.unique()],
        "requirement_records": await mine(CustomerRequirement),
        "site_assessments": await mine(SiteAssessment),
        "meetings": await mine(InvestorMeeting),
    }


class NeedIn(In):
    category: Annotated[str, Field(min_length=1, max_length=60)] = "general"
    description: Annotated[str, Field(min_length=1, max_length=5000)]
    is_essential: bool = True
    source: Annotated[str, Field(min_length=1, max_length=2000)]
    can_meet: CanMeet = CanMeet.TO_CHECK
    basis: Text | None = None


NeedPatch = patch_of(NeedIn)


class NewNeedIn(NeedIn):
    lead_id: int | None = None
    opportunity_id: int | None = None


class SiteIn(In):
    site_name: Short
    address: Text | None = None
    planned_on: date | None = None
    assessed_on: date | None = None
    assessor: Annotated[str, Field(max_length=200)] | None = None
    structure: Annotated[str, Field(max_length=300)] | None = None
    material: Annotated[str, Field(max_length=300)] | None = None
    height_m: Annotated[Decimal, Field(gt=0, le=2000, decimal_places=2)] | None = None
    area_sqm: Annotated[Decimal, Field(gt=0, le=10**9, decimal_places=2)] | None = None
    surface_condition: Text | None = None
    existing_coating: Text | None = None
    access_note: Text | None = None
    utilities_note: Text | None = None
    obstacles: Text | None = None
    hazards: Text | None = None
    airspace_note: Text | None = None
    airspace_source: Annotated[str, Field(max_length=1000)] | None = None
    permissions_needed: Text | None = None
    customer_rules: Text | None = None
    notes: Text | None = None


SitePatch = patch_of(SiteIn)


class SiteOutcomeIn(In):
    outcome: SiteOutcome
    note: Annotated[str, Field(min_length=1, max_length=5000)]


def _check_basis(can_meet: CanMeet, basis: str | None) -> None:
    if can_meet != CanMeet.TO_CHECK and not (basis or "").strip():
        raise SalesError("Say why you believe we can or cannot meet this")


@router.post("/needs", status_code=201)
async def add_need(payload: NewNeedIn, session: Session, caller: Caller):
    """Record one thing the customer needs, and who said so."""
    if payload.opportunity_id:
        await find(session, SalesOpportunity, payload.opportunity_id)
    elif payload.lead_id:
        await find(session, SalesLead, payload.lead_id)
    else:
        raise HTTPException(status_code=422, detail="Say which lead or opportunity")
    async with refusals():
        _check_basis(payload.can_meet, payload.basis)
        item = await Sites(session, caller).save(
            CustomerRequirement(), payload.model_dump(), "requirement"
        )
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.patch("/needs/{need_id}")
async def change_need(
    need_id: int, payload: NeedPatch, session: Session, caller: Caller  # type: ignore
):
    item = await find(session, CustomerRequirement, need_id)
    values = sent(payload, "category", "description", "is_essential", "source", "can_meet")
    async with refusals():
        _check_basis(values.get("can_meet", item.can_meet), values.get("basis", item.basis))
        await Sites(session, caller).save(item, values, "requirement")
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.post("/opportunities/{opportunity_id}/sites", status_code=201)
async def add_site(opportunity_id: int, payload: SiteIn, session: Session, caller: Caller):
    opportunity = await find(session, SalesOpportunity, opportunity_id)
    async with refusals():
        item = await Sites(session, caller).save(
            SiteAssessment(account_id=opportunity.account_id, opportunity_id=opportunity.id),
            payload.model_dump(),
            "site",
        )
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.patch("/sites/{site_id}")
async def change_site(
    site_id: int, payload: SitePatch, session: Session, caller: Caller  # type: ignore
):
    item = await find(session, SiteAssessment, site_id)
    async with refusals():
        await Sites(session, caller).save(item, sent(payload, "site_name"), "site")
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.post("/sites/{site_id}/outcome")
async def conclude_site(site_id: int, payload: SiteOutcomeIn, session: Session, caller: Caller):
    """Say whether the site can be worked on. Refused until enough is recorded."""
    item = await find(session, SiteAssessment, site_id)
    async with refusals():
        await Sites(session, caller).finish(item, payload.outcome, payload.note)
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.patch("/opportunities/{opportunity_id}")
async def change_opportunity(
    opportunity_id: int, payload: OpportunityPatch, session: Session, caller: Caller  # type: ignore
):
    item = await find(session, SalesOpportunity, opportunity_id)
    values = sent(payload, "name", "probability", "feasibility")
    async with refusals():
        if values.pop("version") != item.version:
            raise SalesError("Someone else changed this. Reload and try again.")
        await Pipeline(session, caller).update_opportunity(item, values)
        await session.commit()
    return opportunity_out(item)


@router.post("/opportunities/{opportunity_id}/stage")
async def move_opportunity(
    opportunity_id: int, payload: OpportunityStageIn, session: Session, caller: Caller
):
    item = await find(session, SalesOpportunity, opportunity_id)
    async with refusals():
        await Pipeline(session, caller).move_opportunity(item, payload.stage, payload.reason)
        await session.commit()
    return opportunity_out(item)


# -- products ------------------------------------------------------------------------


class ProductIn(In):
    sku: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")]
    name: Short
    is_service: bool = False
    description: Text | None = None
    unit: Annotated[str, Field(min_length=1, max_length=40)] = "Nos"
    hsn_sac: Annotated[str, Field(pattern=r"^\d{4,8}$")] | None = None
    currency: Currency = "INR"
    list_price: Money | None = None
    floor_price: Money | None = None
    tax_rate: Percent | None = None
    is_active: bool = True


ProductPatch = patch_of(ProductIn, "sku", "currency")


class ClaimIn(In):
    statement: Annotated[str, Field(min_length=1, max_length=2000)]
    evidence: Text | None = None


def product_out(product: Product) -> dict[str, Any]:
    return out(product, claims=[out(c) for c in product.claims])


@router.get("/products")
async def list_products(session: Session):
    rows = await session.scalars(select(Product).order_by(Product.sku))
    return {"items": [product_out(p) for p in rows]}


@router.post("/products", status_code=201)
async def add_product(payload: ProductIn, session: Session, caller: Caller):
    caller.require("sales.approve")
    async with refusals():
        product = Product(claims=[], **payload.model_dump())
        session.add(product)
        await session.flush()
        record(
            session, caller, "product.created", "sales_product", product.id, payload.model_dump()
        )
        await session.commit()
    return product_out(product)


@router.patch("/products/{product_id}")
async def change_product(
    product_id: int, payload: ProductPatch, session: Session, caller: Caller  # type: ignore
):
    """Prices, floors and tax rates decide what may be quoted, so this needs approval rights."""
    caller.require("sales.approve")
    product = await find(session, Product, product_id)
    changes = apply_changes(product, sent(payload, "name", "is_service", "unit", "is_active"))
    record(session, caller, "product.saved", "sales_product", product.id, changes)
    await session.commit()
    return product_out(product)


@router.post("/products/{product_id}/claims", status_code=201)
async def add_claim(product_id: int, payload: ClaimIn, session: Session, caller: Caller):
    product = await find(session, Product, product_id)
    claim = ProductClaim(product_id=product.id, **payload.model_dump())
    session.add(claim)
    await session.flush()
    record(session, caller, "claim.created", "product_claim", claim.id, payload.model_dump())
    await session.commit()
    return out(claim)


@router.post("/claims/{claim_id}/verify")
async def verify_claim(claim_id: int, session: Session, caller: Caller):
    """Vouch for a claim. Only verified claims appear in anything customers see."""
    caller.require("sales.approve")
    claim = await find(session, ProductClaim, claim_id)
    if not (claim.evidence or "").strip():
        raise HTTPException(status_code=409, detail="Record the evidence before verifying it")
    claim.verified_by, claim.verified_at = caller.name, utcnow()
    record(session, caller, "claim.verified", "product_claim", claim.id)
    await session.commit()
    return out(claim)


# -- proposals, quotations and orders ----------------------------------------------------


class LineIn(In):
    product_id: int
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4)]
    unit_price: Money | None = None
    discount_percent: Percent = Decimal(0)
    description: Text | None = None


class DocumentPatch(In):
    title: Short | None = None
    scope: Text | None = None
    exclusions: Text | None = None
    payment_terms: Text | None = None
    delivery_estimate: Text | None = None
    valid_until: date | None = None
    lines: Annotated[list[LineIn], Field(max_length=200)] | None = None


class DocumentIn(DocumentPatch):
    kind: DocumentKind
    title: Short
    revises_id: int | None = None


class AnswerIn(In):
    accepted: bool
    evidence: Annotated[str, Field(min_length=1, max_length=5000)]


class OrderIn(In):
    po_number: Annotated[str, Field(min_length=1, max_length=100)]
    po_date: date
    po_evidence: Annotated[str, Field(min_length=1, max_length=1000)]
    amount: Money
    deliver_by: date | None = None


class OrderStateIn(In):
    state: OrderState
    note: Text | None = None


def document_out(document: SalesDocument) -> dict[str, Any]:
    return out(
        document,
        account_name=document.opportunity.account.name,
        lines=[out(x, sku=x.product.sku) for x in document.lines],
        claims=documents.claims_of(document),
        check=documents.promises_in(document),
        below_floor=documents.below_floor(document),
    )


@router.post("/opportunities/{opportunity_id}/documents", status_code=201)
async def add_document(opportunity_id: int, payload: DocumentIn, session: Session, caller: Caller):
    opportunity = await find(session, SalesOpportunity, opportunity_id)
    values = payload.model_dump()
    revises = None
    if values.pop("revises_id"):
        revises = await find(session, SalesDocument, payload.revises_id)
        if revises.opportunity_id != opportunity_id:
            raise HTTPException(status_code=422, detail="That document is for another opportunity")
    async with refusals():
        document = await documents.DocumentService(session, caller).draft(
            opportunity, revises=revises, lines=values.pop("lines") or [], **values
        )
        await session.commit()
    return document_out(document)


@router.patch("/documents/{document_id}")
async def change_document(
    document_id: int, payload: DocumentPatch, session: Session, caller: Caller
):
    document = await find(session, SalesDocument, document_id)
    async with refusals():
        await documents.DocumentService(session, caller).revise(document, **sent(payload, "title"))
        await session.commit()
    return document_out(document)


@router.get("/documents/{document_id}/pdf")
async def document_pdf(document_id: int, session: Session):
    document = await find(session, SalesDocument, document_id)
    return Response(
        documents.render_pdf(document, get_settings().company_name),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{document.number}.pdf"'},
    )


@router.post("/documents/{document_id}/request-issue")
async def request_issue(document_id: int, session: Session, caller: Caller):
    document = await find(session, SalesDocument, document_id)
    async with refusals():
        request = await documents.DocumentService(session, caller).request_issue(document)
        await session.commit()
    return approval_out(request, caller)


@router.post("/documents/{document_id}/issue")
async def issue_document(document_id: int, session: Session, caller: Caller):
    document = await find(session, SalesDocument, document_id)
    async with refusals():
        await documents.DocumentService(session, caller).issue(document)
        await session.commit()
    return document_out(document)


@router.post("/documents/{document_id}/answer")
async def answer_document(document_id: int, payload: AnswerIn, session: Session, caller: Caller):
    document = await find(session, SalesDocument, document_id)
    async with refusals():
        await documents.DocumentService(session, caller).respond(document, **payload.model_dump())
        await session.commit()
    return document_out(document)


def order_out(order: CustomerOrder) -> dict[str, Any]:
    return out(order, account_name=order.account.name, document_number=order.document.number)


@router.post("/documents/{document_id}/order", status_code=201)
async def record_order(document_id: int, payload: OrderIn, session: Session, caller: Caller):
    document = await find(session, SalesDocument, document_id)
    async with refusals():
        order = await documents.DocumentService(session, caller).record_order(
            document, **payload.model_dump()
        )
        await session.commit()
    return order_out(order)


@router.get("/orders")
async def list_orders(session: Session, limit: Limit = 100, offset: Offset = 0):
    query = select(CustomerOrder)
    total, rows = await page(session, query, [CustomerOrder.id.desc()], limit, offset)
    return {"total": total, "items": [order_out(r) for r in rows]}


@router.post("/orders/{order_id}/state")
async def advance_order(order_id: int, payload: OrderStateIn, session: Session, caller: Caller):
    order = await find(session, CustomerOrder, order_id)
    if payload.state in (OrderState.CONFIRMED, OrderState.CANCELLED):
        caller.require("sales.approve")
    async with refusals():
        await documents.DocumentService(session, caller).advance_order(
            order, payload.state, payload.note
        )
        await session.commit()
    return order_out(order)


# -- writing to customers ------------------------------------------------------------


class DraftIn(In):
    contact_id: int
    lead_id: int
    purpose: outreach.Purpose
    subject_choice: Annotated[int, Field(ge=0, le=9)] = 0
    opening_choice: Annotated[int, Field(ge=0, le=9)] = 0


class MeaningIn(In):
    reply_class: ReplyClass


class LinkedInIn(In):
    contact_id: int
    lead_id: int


class MessagePatch(In):
    subject: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    body_text: Annotated[str, Field(min_length=1, max_length=20_000)] | None = None


class WithdrawIn(In):
    reason: Annotated[str, Field(min_length=3, max_length=2000)]


class SettleIn(In):
    sent: bool
    note: Annotated[str, Field(min_length=1, max_length=2000)]


class ReplyIn(In):
    text: Annotated[str, Field(min_length=1, max_length=100_000)]
    lead_id: int | None = None
    external_id: Annotated[str, Field(max_length=300)] | None = None
    reply_class: ReplyClass | None = None


def message_out(message: OutreachMessage) -> dict[str, Any]:
    return out(message)


def _service(session, caller) -> outreach.SalesOutreach:
    return outreach.SalesOutreach(session, caller, get_settings())


async def _sales_message(session, message_id: int) -> OutreachMessage:
    message = await session.get(OutreachMessage, message_id)
    # Investor messages share the table and are none of sales' business.
    if message is None or message.sales_contact_id is None:
        raise HTTPException(status_code=404, detail=f"No message {message_id}")
    return message


@router.get("/messages")
async def list_messages(session: Session, limit: Limit = 100, offset: Offset = 0):
    query = select(OutreachMessage).where(OutreachMessage.sales_contact_id.is_not(None))
    total, rows = await page(session, query, [OutreachMessage.id.desc()], limit, offset)
    return {"total": total, "items": await messages_out(session, rows)}


@router.post("/messages", status_code=201)
async def draft_message(payload: DraftIn, session: Session, caller: Caller):
    contact = await find(session, SalesContact, payload.contact_id)
    lead = await find(session, SalesLead, payload.lead_id)
    async with refusals():
        message = await _service(session, caller).draft(
            contact,
            lead,
            payload.purpose,
            sender=await sender_name(session, caller),
            subject_choice=payload.subject_choice,
            opening_choice=payload.opening_choice,
        )
        await session.commit()
    return message_out(message)


@router.get("/message-options")
async def message_options(
    contact_id: int, lead_id: int, purpose: outreach.Purpose, session: Session, caller: Caller
):
    """The subjects and openings to choose from, for this person."""
    contact = await find(session, SalesContact, contact_id)
    lead = await find(session, SalesLead, lead_id)
    return await _service(session, caller).options(contact, lead, purpose)


async def _reply(session, reply_id: int):
    entry = await find(session, SalesActivity, reply_id)
    if entry.kind != ActivityKind.EMAIL_REPLY or entry.contact_id is None:
        raise HTTPException(status_code=404, detail=f"No reply {reply_id}")
    contact = await find(session, SalesContact, entry.contact_id)
    return entry, contact, await session.get(SalesLead, entry.lead_id or 0)


@router.post("/replies/{reply_id}/meaning")
async def correct_reply(reply_id: int, payload: MeaningIn, session: Session, caller: Caller):
    """Say what a reply meant, where the fixed rules got it wrong."""
    entry, contact, lead = await _reply(session, reply_id)
    async with refusals():
        await _service(session, caller).reclassify(contact, entry, payload.reply_class, lead)
        await session.commit()
        await session.refresh(entry)
    return out(entry)


@router.post("/replies/{reply_id}/answer", status_code=201)
async def draft_answer(reply_id: int, session: Session, caller: Caller):
    """Draft an answer to finish. It needs approval like any other message."""
    entry, contact, lead = await _reply(session, reply_id)
    async with refusals():
        message = await _service(session, caller).draft_answer(
            contact, entry, lead, sender=await sender_name(session, caller)
        )
        await session.commit()
        await session.refresh(message)
    return message_out(message)


@router.patch("/messages/{message_id}")
async def edit_message(message_id: int, payload: MessagePatch, session: Session, caller: Caller):
    """Edit a draft. Any approval it had is withdrawn."""
    message = await _sales_message(session, message_id)
    async with refusals():
        await _service(session, caller).edit(message, payload.model_dump())
        await session.commit()
    return message_out(message)


@router.post("/messages/{message_id}/approve")
async def approve_message(message_id: int, session: Session, caller: Caller):
    message = await _sales_message(session, message_id)
    async with refusals():
        await _service(session, caller).approve(message)
        await session.commit()
    return message_out(message)


@router.post("/messages/{message_id}/reserve-send")
async def queue_message(message_id: int, session: Session, caller: Caller):
    """Queue an approved message. The worker sends it if Gmail is connected."""
    message = await _sales_message(session, message_id)
    async with refusals():
        await _service(session, caller).reserve(message)
        await session.commit()
    return message_out(message)


@router.post("/messages/{message_id}/gmail-draft")
async def leave_draft(message_id: int, session: Session, caller: Caller):
    """Put an approved message in Gmail's Drafts, to be sent by hand."""
    message = await _sales_message(session, message_id)
    async with refusals():
        contact = await find(session, SalesContact, message.sales_contact_id)
        await _service(session, caller).leave_draft(contact, message, mailbox())
        await session.commit()
    return message_out(message)


@router.post("/messages/{message_id}/withdraw")
async def withdraw_message(message_id: int, payload: WithdrawIn, session: Session, caller: Caller):
    """Give up a message that has not gone out."""
    message = await _sales_message(session, message_id)
    async with refusals():
        await _service(session, caller).withdraw(message, payload.reason)
        await session.commit()
        await session.refresh(message)
    return message_out(message)


@router.post("/messages/{message_id}/settle")
async def settle_message(message_id: int, payload: SettleIn, session: Session, caller: Caller):
    """Say whether a draft, or a send nobody confirmed, really went out."""
    message = await _sales_message(session, message_id)
    async with refusals():
        await _service(session, caller).settle(message, payload.sent, payload.note)
        await outreach.sync_sent(session)
        await session.commit()
    return message_out(message)


@router.post("/linkedin", status_code=201)
async def queue_linkedin(payload: LinkedInIn, session: Session, caller: Caller):
    contact = await find(session, SalesContact, payload.contact_id)
    lead = await find(session, SalesLead, payload.lead_id)
    async with refusals():
        task = await _service(session, caller).queue_linkedin(
            contact, lead, await sender_name(session, caller)
        )
        await session.commit()
    return {"task_id": task.id}


@router.post("/contacts/{contact_id}/replies", status_code=201)
async def log_reply(contact_id: int, payload: ReplyIn, session: Session, caller: Caller):
    contact = await find(session, SalesContact, contact_id)
    lead = await find(session, SalesLead, payload.lead_id) if payload.lead_id else None
    if lead and lead.account_id != contact.account_id:
        raise HTTPException(status_code=422, detail="That lead belongs to a different account")
    async with refusals():
        activity = await _service(session, caller).log_reply(
            contact,
            payload.text,
            about=lead,
            lead_id=lead.id if lead else None,
            external_id=payload.external_id,
            reply_class=payload.reply_class,
        )
        await session.commit()
    return out(activity)


_OPT_OUT_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Opt out</title>
<body style="font-family:system-ui;max-width:32rem;margin:4rem auto;padding:0 1rem">
<h1>{title}</h1>{body}</body></html>"""


@public_router.get("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe_page(token: Annotated[str, Query(max_length=1000)]):
    """Ask before acting: mail scanners open every link in a message."""
    if address_from_token(token, get_settings()) is None:
        return HTMLResponse(
            _OPT_OUT_PAGE.format(
                title="This link is not valid", body="<p>Reply STOP to our message instead.</p>"
            ),
            status_code=400,
        )
    form = (
        f'<form method="post" action="?token={quote(token)}">'
        "<p>We will not write to you again.</p><button>Opt out</button></form>"
    )
    return HTMLResponse(_OPT_OUT_PAGE.format(title="Stop our messages?", body=form))


@public_router.post("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe(token: Annotated[str, Query(max_length=1000)], session: Session):
    address = address_from_token(token, get_settings())
    if address is None:
        raise HTTPException(status_code=400, detail="This link is not valid")
    await opt_out(session, address, get_settings())
    await session.commit()
    return HTMLResponse(
        _OPT_OUT_PAGE.format(title="Done", body="<p>You will not hear from us again.</p>")
    )


# -- tenders ---------------------------------------------------------------------------


class CapabilityIn(In):
    kind: Annotated[str, Field(min_length=1, max_length=50)]
    name: Short
    evidence: Text | None = None
    valid_until: date | None = None


class TenderIn(SourceIn):
    reference: Annotated[str, Field(min_length=1, max_length=200)]
    title: Annotated[str, Field(min_length=1, max_length=500)]
    buyer: Short
    scope: Text | None = None
    currency: Currency = "INR"
    estimated_value: Money | None = None
    emd_amount: Money | None = None
    tender_fee: Money | None = None
    bid_security: Text | None = None
    submission_route: Text | None = None
    clarification_by: date | None = None
    closes_on: date | None = None


class RequirementIn(In):
    kind: RequirementKind
    text: Annotated[str, Field(min_length=1, max_length=5000)]
    is_mandatory: bool = True
    capability_id: int | None = None
    ruled_out: bool = False


class RequirementPatch(In):
    capability_id: int | None = None
    ruled_out: bool | None = None


class TenderStateIn(In):
    state: TenderState
    note: Annotated[str, Field(min_length=1, max_length=5000)]


class TenderTextIn(In):
    text: Annotated[str, Field(min_length=1, max_length=500_000)]


def tender_out(tender: Tender) -> dict[str, Any]:
    return out(tender, assessment=json_safe(tenders.assess(tender)))


@router.get("/capabilities")
async def list_capabilities(session: Session):
    rows = await session.scalars(select(CompanyCapability).order_by(CompanyCapability.name))
    return {"items": [out(c) for c in rows]}


@router.post("/capabilities", status_code=201)
async def add_capability(payload: CapabilityIn, session: Session, caller: Caller):
    async with refusals():
        item = CompanyCapability(**payload.model_dump())
        session.add(item)
        await session.flush()
        record(session, caller, "capability.created", "company_capability", item.id)
        await session.commit()
    return out(item)


@router.post("/capabilities/{capability_id}/verify")
async def verify_capability(capability_id: int, session: Session, caller: Caller):
    caller.require("sales.approve")
    item = await find(session, CompanyCapability, capability_id)
    if not (item.evidence or "").strip():
        raise HTTPException(status_code=409, detail="Record the evidence before verifying it")
    item.verified_by, item.verified_at = caller.name, utcnow()
    record(session, caller, "capability.verified", "company_capability", item.id)
    await session.commit()
    return out(item)


@router.post("/tenders/read")
async def read_tender(payload: TenderTextIn):
    """Suggest fields from pasted tender text. Saves nothing."""
    return {"suggestions": json_safe(tenders.extract_fields(payload.text))}


@router.get("/tenders")
async def list_tenders(session: Session, limit: Limit = 100, offset: Offset = 0):
    query = select(Tender)
    order = [Tender.closes_on.asc().nulls_last(), Tender.id]
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [tender_out(r) for r in rows]}


@router.post("/tenders", status_code=201)
async def add_tender(payload: TenderIn, session: Session, caller: Caller):
    if not (payload.source_url or payload.evidence):
        raise HTTPException(status_code=422, detail="Give the source of this tender")
    async with refusals():
        tender = Tender(requirements=[], **payload.model_dump())
        session.add(tender)
        await session.flush()
        record(session, caller, "tender.created", "tender", tender.id)
        await session.commit()
    return tender_out(tender)


@router.post("/tenders/{tender_id}/requirements", status_code=201)
async def add_requirement(tender_id: int, payload: RequirementIn, session: Session, caller: Caller):
    tender = await find(session, Tender, tender_id)
    if payload.capability_id:
        await find(session, CompanyCapability, payload.capability_id)
    item = TenderRequirement(tender_id=tender.id, **payload.model_dump())
    session.add(item)
    await session.flush()
    record(session, caller, "tender.requirement", "tender", tender.id, payload.model_dump())
    await session.commit()
    return tender_out(await _reload_tender(session, tender_id))


@router.patch("/requirements/{requirement_id}")
async def change_requirement(
    requirement_id: int, payload: RequirementPatch, session: Session, caller: Caller
):
    item = await find(session, TenderRequirement, requirement_id)
    values = sent(payload, "ruled_out")
    if values.get("capability_id"):
        await find(session, CompanyCapability, values["capability_id"])
    record(
        session, caller, "tender.requirement", "tender", item.tender_id, apply_changes(item, values)
    )
    await session.commit()
    return tender_out(await _reload_tender(session, item.tender_id))


async def _reload_tender(session, tender_id: int) -> Tender:
    session.expire_all()
    return await session.get(Tender, tender_id, populate_existing=True)


@router.post("/tenders/{tender_id}/state")
async def move_tender(tender_id: int, payload: TenderStateIn, session: Session, caller: Caller):
    tender = await find(session, Tender, tender_id)
    async with refusals():
        await tenders.move(session, tender, payload.state, payload.note, caller)
        await session.commit()
    return tender_out(tender)
