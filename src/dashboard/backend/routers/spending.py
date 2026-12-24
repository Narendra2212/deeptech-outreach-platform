"""Spending API: budgets, purchases, bills, payments made, cash and runway."""

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.orm import undefer

from src.compliance.service import today
from src.config.settings import get_settings
from src.core.audit import json_safe, record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Limit,
    Money,
    Offset,
    Text,
    approval_of,
    as_download,
    find,
    out,
    page,
    patch_of,
    read_upload,
    refusals,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.projects.models import Milestone, Project, ProjectState
from src.projects.service import OPEN, awarded_grants
from src.spending import service
from src.spending.models import (
    Bill,
    BillFile,
    BillState,
    Budget,
    BudgetState,
    CashBalance,
    Purchase,
    PurchaseState,
    RecurringCost,
)
from src.spending.service import NOTHING, ZERO, Spending, paid, seen_by, usage, vendor_key
from src.tax.models import TaxProfile
from src.utils.reading import bill_fields, pdf_text

router = APIRouter(prefix="/api/spending", tags=["spending"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=5000)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]


class LineIn(In):
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    amount: Amount


Lines = Annotated[list[LineIn], Field(min_length=1, max_length=100)]


class _BudgetIn(In):
    name: Name
    starts_on: date | None = None
    ends_on: date | None = None
    note: Text | None = None
    confidential: bool = False


class BudgetIn(_BudgetIn):
    project_id: int | None = None
    currency: Currency | None = None
    lines: Lines
    reason: Reason | None = None


BudgetPatch = patch_of(_BudgetIn)


class ProposalIn(In):
    lines: Lines
    reason: Reason | None = None


class ReasonIn(In):
    reason: Reason


class _ChargedIn(In):
    budget_line_id: int | None = None
    grant_line_id: int | None = None
    milestone_id: int | None = None


class PurchaseLineIn(In):
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    quantity: Quantity
    unit_price: Money


class PurchaseIn(_ChargedIn):
    title: Name
    reason: Reason
    vendor: Name
    quotes: Text | None = None
    currency: Currency = "INR"
    extra_charges: Money = Decimal(0)
    needed_by: date | None = None
    lines: Annotated[list[PurchaseLineIn], Field(min_length=1, max_length=200)]


PurchasePatch = patch_of(PurchaseIn)


class OrderedIn(In):
    ordered_on: date
    reference: Name


class ReceivedIn(In):
    received_on: date
    note: Reason


class BillIn(_ChargedIn):
    vendor: Name
    number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    billed_on: date
    due_on: date | None = None
    currency: Currency = "INR"
    amount: Amount
    tax: Money | None = None
    note: Text | None = None
    purchase_id: int | None = None
    recurring_id: int | None = None


BillPatch = patch_of(BillIn)


class PaymentIn(In):
    amount: Amount
    paid_on: date
    bank_reference: Name
    paid_to: Name | None = None


class BalanceIn(In):
    on: date
    currency: Currency = "INR"
    #: Below nothing when the account is overdrawn.
    amount: Annotated[Decimal, Field(max_digits=20, decimal_places=2)]
    source: Name


class MonthlyIn(In):
    name: Name
    amount: Amount
    currency: Currency = "INR"
    starts_on: date
    ends_on: date | None = None


MonthlyPatch = patch_of(MonthlyIn)


def _desk(session, caller) -> Spending:
    return Spending(session, caller, get_settings())


# -- budgets ------------------------------------------------------------------------


def _line(line_id: int, category: str, amount: Decimal, use: dict, **extra: Any) -> dict[str, Any]:
    gone = use["committed"] + use["billed"]
    return {
        "id": line_id,
        "category": category,
        "planned": str(amount),
        **{k: str(v) for k, v in use.items()},
        "left": str(amount - gone),
        "over": gone > amount,
        **extra,
    }


def _totals(lines: list[dict[str, Any]]) -> dict[str, str]:
    keys = ("planned", "committed", "billed", "paid", "left")
    return {k: str(sum((Decimal(line[k]) for line in lines), ZERO)) for k in keys}


def budget_out(item: Budget, used: dict) -> dict[str, Any]:
    lines = [_line(x.id, x.category, x.amount, used.get(x.id, NOTHING)) for x in item.lines]
    return out(
        item,
        project_name=item.project.name if item.project else None,
        lines=lines,
        totals=_totals(lines),
    )


@router.get("/budgets")
async def list_budgets(session: Session, caller: Caller):
    """Agreed budgets against what was ordered, billed and paid. Grants beside them."""
    query = select(Budget).order_by(Budget.state, Budget.name)
    if not caller.can("finance.read"):
        query = query.where(Budget.confidential.is_(False))
    used = await usage(session, "budget_line_id")
    budgets = [budget_out(b, used) for b in (await session.scalars(query)).unique()]

    promised = await usage(session, "grant_line_id")
    gone = await service.grant_use(session)
    grants = []
    for grant in await awarded_grants(session):
        lines = []
        for x in grant.budget:
            use = promised.get(x.id, NOTHING)
            # What the grant's own record holds, with bills not charged to it yet.
            spent = {**use, "billed": gone.get(x.id, ZERO) - use["committed"]}
            lines.append(_line(x.id, x.category, x.amount, spent))
        grants.append(
            {"id": grant.id, "name": grant.programme, "funder": grant.funder,
             "currency": grant.currency, "lines": lines, "totals": _totals(lines)}
        )  # fmt: skip
    return {"budgets": budgets, "grants": grants}


@router.post("/budgets", status_code=201)
async def add_budget(payload: BudgetIn, session: Session, caller: Caller):
    values = payload.model_dump(exclude={"lines", "reason"}, exclude_none=True)
    lines = [(x.category, x.amount) for x in payload.lines]
    async with refusals():
        item = await _desk(session, caller).add_budget(values, lines, payload.reason)
        await session.commit()
        return budget_out(item, {})


async def _budget(session, item: Budget) -> dict[str, Any]:
    await session.commit()
    return budget_out(item, await usage(session, "budget_line_id")) | {
        "approval": await approval_of(session, "budget", item.id)
    }


@router.get("/budgets/{budget_id}")
async def get_budget(budget_id: int, session: Session, caller: Caller):
    async with refusals():
        return await _budget(session, await _desk(session, caller).budget(budget_id))


@router.patch("/budgets/{budget_id}")
async def change_budget(
    budget_id: int, payload: BudgetPatch, session: Session, caller: Caller  # type: ignore
):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.change_budget(
            await desk.budget(budget_id), sent(payload, "name", "confidential")
        )
        return await _budget(session, item)


@router.post("/budgets/{budget_id}/proposal")
async def propose(budget_id: int, payload: ProposalIn, session: Session, caller: Caller):
    """Ask for new amounts. The agreed ones stay in force until approval."""
    async with refusals():
        desk = _desk(session, caller)
        lines = [(x.category, x.amount) for x in payload.lines]
        request = await desk.propose(await desk.budget(budget_id), lines, payload.reason)
        await session.commit()
    return approval_out(request, caller)


@router.delete("/budgets/{budget_id}/proposal")
async def drop_proposal(budget_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        return await _budget(session, await desk.drop_proposal(await desk.budget(budget_id)))


@router.post("/budgets/{budget_id}/proposal/apply")
async def apply_proposal(budget_id: int, session: Session, caller: Caller):
    """Put approved amounts into force."""
    async with refusals():
        desk = _desk(session, caller)
        return await _budget(session, await desk.apply_proposal(await desk.budget(budget_id)))


@router.post("/budgets/{budget_id}/close")
async def close_budget(budget_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.close_budget(await desk.budget(budget_id), payload.reason)
        return await _budget(session, item)


@router.get("/choices")
async def choices(session: Session, caller: Caller):
    """What a purchase or bill can be put on: agreed budgets, grants, open milestones."""
    budgets = select(Budget).where(Budget.state == BudgetState.ACTIVE).order_by(Budget.name)
    if not caller.can("finance.read"):
        budgets = budgets.where(Budget.confidential.is_(False))
    milestones = (
        select(Milestone)
        .join(Milestone.project)
        .where(Milestone.state.in_(OPEN), Project.state == ProjectState.ACTIVE)
        .order_by(Project.name, Milestone.due_on)
    )
    orders = (
        select(Purchase)
        .where(
            Purchase.state.in_([PurchaseState.ORDERED, PurchaseState.RECEIVED]),
            *seen_by(caller, Purchase),
        )
        .order_by(Purchase.id.desc())
    )
    monthly = []
    if caller.can("finance.read"):
        monthly = [
            {"id": c.id, "name": c.name, "currency": c.currency, "amount": str(c.amount)}
            for c in await session.scalars(select(RecurringCost).order_by(RecurringCost.name))
            if c.ends_on is None or c.ends_on >= today() - timedelta(days=62)
        ]
    return {
        "budget_lines": [
            {"id": x.id, "name": f"{b.name}: {x.category}", "currency": b.currency}
            for b in (await session.scalars(budgets)).unique()
            for x in b.lines
        ],
        "grant_lines": [
            {"id": x.id, "name": f"{g.programme}: {x.category}", "currency": g.currency}
            for g in await awarded_grants(session)
            for x in g.budget
        ],
        "milestones": [
            {"id": m.id, "name": f"{m.project.name}: {m.title}", "currency": m.project.currency}
            for m in (await session.scalars(milestones)).unique()
        ],
        "purchases": [
            {"id": p.id, "name": f"{p.title}, {p.vendor}", "vendor": p.vendor,
             "currency": p.currency, "total": str(p.total)}
            for p in (await session.scalars(orders)).unique()
        ],
        "monthly_costs": monthly,
        "projects": [
            {"id": p.id, "name": p.name, "currency": p.currency}
            for p in await session.scalars(
                select(Project).where(Project.state == ProjectState.ACTIVE).order_by(Project.name)
            )
        ],
    }  # fmt: skip


# -- purchases ------------------------------------------------------------------------


async def _charged_to(session, item: Purchase | Bill) -> dict[str, Any]:
    line, step = item.budget_line, item.milestone
    grant = None
    if item.grant_line_id:
        for application in await awarded_grants(session):
            for x in application.budget:
                if x.id == item.grant_line_id:
                    grant = {"id": application.id, "name": f"{application.programme}: {x.category}"}
    return {
        "budget": line and {"id": line.budget_id, "name": f"{line.budget.name}: {line.category}"},
        "grant": grant,
        "milestone": step and {"id": step.id, "name": f"{step.project.name}: {step.title}"},
    }


def purchase_row(item: Purchase, billed: Decimal) -> dict[str, Any]:
    waiting = item.state in (PurchaseState.ORDERED, PurchaseState.RECEIVED)
    return out(
        item,
        billed=str(billed),
        to_be_billed=str(max(item.total - billed, ZERO)) if waiting else "0.00",
    )


async def _purchase(session, item: Purchase) -> dict[str, Any]:
    bills = await session.scalars(
        select(Bill).where(Bill.purchase_id == item.id).order_by(Bill.billed_on, Bill.id)
    )
    bills = list(bills.unique())
    billed = sum((b.amount for b in bills if b.state != BillState.VOID), ZERO)
    return purchase_row(item, billed) | {
        "lines": [out(x, total=str((x.quantity * x.unit_price).quantize(Decimal("0.01"))))
                  for x in item.lines],
        "bills": [out(b) for b in bills],
        "charged_to": await _charged_to(session, item),
        "approval": await approval_of(session, "purchase", item.id),
    }  # fmt: skip


@router.get("/purchases")
async def list_purchases(
    session: Session,
    caller: Caller,
    state: PurchaseState | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = select(Purchase).where(*seen_by(caller, Purchase))
    if state:
        query = query.where(Purchase.state == state)
    if q:
        query = query.where(
            or_(Purchase.title.icontains(q, autoescape=True),
                Purchase.vendor.icontains(q, autoescape=True))
        )  # fmt: skip
    total, rows = await page(session, query, [Purchase.id.desc()], limit, offset)
    billed = dict(
        (
            await session.execute(
                select(Bill.purchase_id, func.sum(Bill.amount))
                .where(Bill.purchase_id.in_([p.id for p in rows]), Bill.state != BillState.VOID)
                .group_by(Bill.purchase_id)
            )
        ).all()
    )
    return {"total": total, "items": [purchase_row(p, billed.get(p.id, ZERO)) for p in rows]}


@router.post("/purchases", status_code=201)
async def add_purchase(payload: PurchaseIn, session: Session, caller: Caller):
    values = payload.model_dump()
    lines = values.pop("lines")
    async with refusals():
        item = await _desk(session, caller).add_purchase(values, lines)
        await session.commit()
        return await _purchase(session, item)


@router.get("/purchases/{purchase_id}")
async def get_purchase(purchase_id: int, session: Session, caller: Caller):
    async with refusals():
        return await _purchase(session, await _desk(session, caller).purchase(purchase_id))


@router.patch("/purchases/{purchase_id}")
async def change_purchase(
    purchase_id: int, payload: PurchasePatch, session: Session, caller: Caller  # type: ignore
):
    values = sent(payload, "title", "reason", "vendor", "currency", "extra_charges", "lines")
    lines = values.pop("lines", None)
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.change_purchase(await desk.purchase(purchase_id), values, lines)
        await session.commit()
        return await _purchase(session, item)


@router.post("/purchases/{purchase_id}/request-approval")
async def request_purchase(purchase_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        request = await desk.request_purchase(await desk.purchase(purchase_id, lock=True))
        await session.commit()
    return approval_out(request, caller)


@router.post("/purchases/{purchase_id}/take-back")
async def take_back(purchase_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.take_back(await desk.purchase(purchase_id, lock=True))
        await session.commit()
        return await _purchase(session, item)


@router.post("/purchases/{purchase_id}/ordered")
async def ordered(purchase_id: int, payload: OrderedIn, session: Session, caller: Caller):
    """Record that a person placed the order. Nothing is sent to the vendor."""
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.purchase(purchase_id, lock=True)
        await desk.ordered(item, **payload.model_dump())
        await session.commit()
        return await _purchase(session, item)


@router.post("/purchases/{purchase_id}/received")
async def received(purchase_id: int, payload: ReceivedIn, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.purchase(purchase_id, lock=True)
        await desk.received(item, **payload.model_dump())
        await session.commit()
        return await _purchase(session, item)


@router.post("/purchases/{purchase_id}/end")
async def end_purchase(purchase_id: int, payload: ReasonIn, session: Session, caller: Caller):
    """Cancel it, or close it when nothing more will be billed."""
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.purchase(purchase_id, lock=True)
        await desk.end_purchase(item, payload.reason)
        await session.commit()
        return await _purchase(session, item)


# -- bills --------------------------------------------------------------------------------


def bill_row(item: Bill) -> dict[str, Any]:
    gone = paid(item)
    owed = ZERO if item.state == BillState.VOID else item.amount - gone
    due = item.due_on or item.billed_on
    return out(
        item,
        paid=str(gone),
        owed=str(owed),
        late=owed > 0 and due < today(),
        documents=len(item.files),
    )


async def _bill(session, item: Bill) -> dict[str, Any]:
    order = item.purchase
    return bill_row(item) | {
        "files": [
            json_safe(
                {k: getattr(f, k) for k in ("id", "filename", "size", "added_by", "added_at")}
            )
            for f in item.files
        ],
        "payments": [out(p) for p in item.payments],
        "purchase": order and {"id": order.id, "name": f"{order.title}, {order.vendor}"},
        "monthly_cost": item.recurring and {"id": item.recurring.id, "name": item.recurring.name},
        "charged_to": await _charged_to(session, item),
        #: TDS goes to the tax office, so it is not part of what the vendor is paid.
        "tds_kept": str(await service.kept_back(session, item)),
        "approval": await approval_of(session, "bill", item.id),
    }


@router.get("/bills")
async def list_bills(
    session: Session,
    caller: Caller,
    state: BillState | None = None,
    unpaid: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = select(Bill).where(*seen_by(caller, Bill))
    if state:
        query = query.where(Bill.state == state)
    if unpaid:
        query = query.where(Bill.state.in_([BillState.RECORDED, BillState.APPROVED]))
    if q:
        query = query.where(
            or_(
                Bill.vendor.icontains(q, autoescape=True), Bill.number.icontains(q, autoescape=True)
            )
        )
    order = [func.coalesce(Bill.due_on, Bill.billed_on)] if unpaid else [Bill.billed_on.desc()]
    total, rows = await page(session, query, [*order, Bill.id.desc()], limit, offset)
    return {"total": total, "items": [bill_row(b) for b in rows]}


@router.get("/bills/export")
async def export_bills(session: Session, caller: Caller, start: date, end: date):
    """Bills dated in a period as a spreadsheet, for the accountant."""
    if end < start:
        raise HTTPException(status_code=422, detail="The end is before the start")
    content = await service.bills_csv(session, caller, start, end)
    await session.commit()
    return as_download(content, f"bills-{start}-{end}.csv")


@router.post("/bills", status_code=201)
async def add_bill(payload: BillIn, session: Session, caller: Caller):
    async with refusals():
        item = await _desk(session, caller).add_bill(payload.model_dump())
        await session.commit()
        return await _bill(session, item)


@router.post("/bills/read")
async def read_bill(request: Request, session: Session, caller: Caller):
    """What a PDF bill seems to say, to fill in the form. Nothing is saved."""
    content, _ = await read_upload(request, "bill.pdf")
    async with refusals():
        text = await asyncio.to_thread(pdf_text, content)
    ours = await session.scalar(select(TaxProfile.gstin).limit(1))
    found = await asyncio.to_thread(bill_fields, text, get_settings().company_name, ours)
    known = None
    if vendor := found.get("vendor"):
        # What the last bill of this vendor was put on is a good guess for this one.
        known = await session.scalar(
            select(Bill)
            .where(Bill.vendor_key == vendor_key(vendor["value"]), Bill.state != BillState.VOID,
                   *seen_by(caller, Bill))
            .order_by(Bill.id.desc())
            .limit(1)
        )  # fmt: skip
    same = ("budget_line_id", "milestone_id", "grant_line_id", "recurring_id")
    return json_safe(
        {"found": found,
         "like_last_time": {c: getattr(known, c) for c in same} if known else {},
         "vendor_as_before": known.vendor if known else None}
    )  # fmt: skip


@router.get("/bills/{bill_id}")
async def get_bill(bill_id: int, session: Session, caller: Caller):
    async with refusals():
        return await _bill(session, await _desk(session, caller).bill(bill_id))


@router.patch("/bills/{bill_id}")
async def change_bill(
    bill_id: int, payload: BillPatch, session: Session, caller: Caller  # type: ignore
):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.change_bill(
            await desk.bill(bill_id, lock=True),
            sent(payload, "vendor", "number", "billed_on", "currency", "amount"),
        )
        await session.commit()
        return await _bill(session, item)


@router.post("/bills/{bill_id}/files", status_code=201)
async def attach(
    bill_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(min_length=1, max_length=300)],
):
    """Attach the bill or a receipt. The request body is the file itself."""
    content, name = await read_upload(request, filename)
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.attach(
            await desk.bill(bill_id, lock=True), filename=name, content=content
        )
        await session.commit()
        return await _bill(session, item)


@router.get("/bills/{bill_id}/files/{file_id}")
async def download(bill_id: int, file_id: int, session: Session, caller: Caller):
    async with refusals():
        await _desk(session, caller).bill(bill_id)
        entry = await session.scalar(
            select(BillFile)
            .where(BillFile.id == file_id, BillFile.bill_id == bill_id)
            .options(undefer(BillFile.content))
        )
        if entry is None:
            raise LookupError(f"No file {file_id} on this bill")
        content, name = entry.content, entry.filename
        record(session, caller, "bill.file_opened", "bill", bill_id, {"file": {"to": file_id}})
        await session.commit()
    return as_download(content, name)


@router.post("/bills/{bill_id}/request-approval")
async def submit_bill(bill_id: int, session: Session, caller: Caller):
    """Make it payable. A bill its approved order covers needs no second approval."""
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.bill(bill_id, lock=True)
        request = await desk.submit_bill(item)
        await session.commit()
        return {
            "approval": approval_out(request, caller) if request else None,
            "bill": await _bill(session, item),
        }


@router.post("/bills/{bill_id}/void")
async def void(bill_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.void(await desk.bill(bill_id, lock=True), payload.reason)
        await session.commit()
        return await _bill(session, item)


@router.post("/bills/{bill_id}/payments", status_code=201)
async def pay(bill_id: int, payload: PaymentIn, session: Session, caller: Caller):
    """Record a payment already made at the bank. The platform pays nobody."""
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.pay(await desk.bill(bill_id, lock=True), **payload.model_dump())
        await session.commit()
        return await _bill(session, item)


@router.post("/bills/{bill_id}/payments/{payment_id}/undo")
async def undo_payment(
    bill_id: int, payment_id: int, payload: ReasonIn, session: Session, caller: Caller
):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.bill(bill_id, lock=True)
        await desk.undo_payment(item, payment_id, payload.reason)
        await session.commit()
        return await _bill(session, item)


@router.post("/bills/{bill_id}/charge-to-grant")
async def charge_to_grant(bill_id: int, session: Session, caller: Caller):
    """Try again after the grant refused a paid bill."""
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.charge_to_grant(await desk.bill(bill_id, lock=True))
        await session.commit()
        return await _bill(session, item)


# -- cash ----------------------------------------------------------------------------------


@router.get("/outlook")
async def get_outlook(session: Session):
    """Cash now, and how long it lasts with everything recorded."""
    return await service.outlook(session)


@router.get("/balances")
async def list_balances(session: Session, limit: Limit = 24):
    rows = await session.scalars(
        select(CashBalance).order_by(CashBalance.on.desc(), CashBalance.currency).limit(limit)
    )
    return {"items": [out(b) for b in rows]}


@router.post("/balances", status_code=201)
async def add_balance(payload: BalanceIn, session: Session, caller: Caller):
    async with refusals():
        item = await _desk(session, caller).record_balance(**payload.model_dump())
        await session.commit()
        return out(item)


@router.get("/monthly-costs")
async def list_monthly(session: Session):
    rows = await session.scalars(select(RecurringCost).order_by(RecurringCost.name))
    return {"items": [out(c) for c in rows]}


@router.post("/monthly-costs", status_code=201)
async def add_monthly(payload: MonthlyIn, session: Session, caller: Caller):
    async with refusals():
        item = await _desk(session, caller).add_recurring(payload.model_dump())
        await session.commit()
        return out(item)


@router.patch("/monthly-costs/{cost_id}")
async def change_monthly(
    cost_id: int, payload: MonthlyPatch, session: Session, caller: Caller  # type: ignore
):
    item = await find(session, RecurringCost, cost_id)
    async with refusals():
        await _desk(session, caller).change_recurring(
            item, sent(payload, "name", "amount", "currency", "starts_on")
        )
        await session.commit()
        return out(item)
