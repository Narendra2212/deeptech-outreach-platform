"""Tax API: registrations, rates, bills, the portal's statement and monthly papers."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import or_, select

from src.compliance.models import Obligation
from src.config.settings import get_settings
from src.core.audit import json_safe
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Link,
    Money,
    Offset,
    Percent,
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
from src.spending.models import Bill, BillState
from src.tax import rules, service
from src.tax.models import (
    BillTax,
    Credit,
    Deduct,
    PortalEntry,
    PortalState,
    SalesInvoice,
    Supply,
    TaxKind,
    TaxPaper,
    TaxRate,
    TdsDeposit,
)
from src.tax.service import TaxDesk

router = APIRouter(prefix="/api/tax", tags=["tax"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Number = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
Period = Annotated[str, Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]
State = Annotated[str, Field(pattern=r"^\d{2}$")]
Hsn = Annotated[str, Field(pattern=r"^\d{4,8}$")]


class ProfileIn(In):
    legal_name: Name
    gstin: Number | None = None
    gst_from: date | None = None
    tan: Number | None = None
    gst_obligation_id: int | None = None
    tds_obligation_id: int | None = None


ProfilePatch = patch_of(ProfileIn)


class RateIn(In):
    kind: TaxKind
    code: Code
    description: Name
    percent: Percent
    single_limit: Money | None = None
    yearly_limit: Money | None = None
    starts_on: date
    ends_on: date | None = None
    source_url: Link


class EndIn(In):
    ends_on: date


class BillTaxIn(In):
    supply: Supply
    vendor_gstin: Number | None = None
    place: State | None = None
    hsn_sac: Hsn | None = None
    taxable: Money = Decimal(0)
    cgst: Money = Decimal(0)
    sgst: Money = Decimal(0)
    igst: Money = Decimal(0)
    cess: Money = Decimal(0)
    credit: Credit = Credit.UNDECIDED
    credit_reason: Reason | None = None
    tds: Deduct = Deduct.UNDECIDED
    tds_reason: Reason | None = None
    tds_rate_id: int | None = None
    tds_percent: Percent | None = None
    tds_base: Money | None = None
    tds_amount: Money | None = None
    tds_on: date | None = None


class ReasonIn(In):
    reason: Reason


class InvoiceIn(In):
    number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
    issued_on: date
    due_on: date | None = None
    customer: Name
    customer_gstin: Number | None = None
    order_id: int | None = None
    place: State
    hsn_sac: Hsn | None = None
    taxable: Money
    cgst: Money = Decimal(0)
    sgst: Money = Decimal(0)
    igst: Money = Decimal(0)
    cess: Money = Decimal(0)


class ReceiptIn(In):
    amount: Amount
    withheld: Money = Decimal(0)
    received_on: date
    bank_reference: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


class DepositIn(In):
    period: Period
    paid_on: date
    tax: Amount
    extra: Money = Decimal(0)
    challan: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    bsr_code: Annotated[str, Field(pattern=r"^\d{7}$")] | None = None
    bank_reference: Annotated[str, Field(max_length=300)] | None = None
    #: Empty means every bill whose TDS waits for that month.
    bill_ids: Annotated[list[int], Field(max_length=500)] | None = None


class PaperIn(In):
    kind: TaxKind
    period: Period


def _desk(session, caller) -> TaxDesk:
    return TaxDesk(session, caller, get_settings())


def tax_out(item: BillTax | None) -> dict[str, Any] | None:
    if item is None:
        return None
    return out(item, gst=str(item.gst), code=item.rate.code if item.rate else None,
               challan=item.deposit.challan if item.deposit else None)  # fmt: skip


def bill_out(bill: Bill, item: BillTax | None) -> dict[str, Any]:
    names = ("id", "vendor", "number", "billed_on", "amount", "tax", "currency", "state")
    return json_safe({n: getattr(bill, n) for n in names}) | {"details": tax_out(item)}


@router.get("")
async def overview(session: Session, caller: Caller):
    """Registrations, what waits for somebody, and the choices the forms offer."""
    profile = await _desk(session, caller).profile()
    duties = []
    if caller.can("compliance.read"):
        rows = await session.execute(
            select(Obligation.id, Obligation.requirement).order_by(Obligation.requirement)
        )
        duties = [{"id": key, "name": name} for key, name in rows]
    return {
        "profile": out(profile) if profile else None,
        "waiting": json_safe(await service.summary(session)),
        "states": rules.STATES,
        "obligations": duties,
        "note": service.NOTE,
    }


@router.put("/profile")
async def set_profile(payload: ProfilePatch, session: Session, caller: Caller):
    async with refusals():
        item = await _desk(session, caller).set_profile(sent(payload, "legal_name"))
        await session.commit()
    return out(item)


# -- rates ----------------------------------------------------------------------


@router.get("/rates")
async def list_rates(session: Session, caller: Caller):
    rows = await session.scalars(
        select(TaxRate).order_by(TaxRate.kind, TaxRate.code, TaxRate.starts_on.desc())
    )
    return {"items": [out(i) for i in rows]}


@router.post("/rates", status_code=201)
async def add_rate(payload: RateIn, session: Session, caller: Caller):
    """Add a rate with its official source. It is used once a second person confirms it."""
    async with refusals():
        item = await _desk(session, caller).add_rate(payload.model_dump())
        await session.commit()
    return out(item)


@router.post("/rates/{rate_id}/confirm")
async def confirm_rate(rate_id: int, session: Session, caller: Caller):
    async with refusals():
        item = await _desk(session, caller).confirm_rate(await find(session, TaxRate, rate_id))
        await session.commit()
    return out(item)


@router.post("/rates/{rate_id}/end")
async def end_rate(rate_id: int, payload: EndIn, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.end_rate(await find(session, TaxRate, rate_id), payload.ends_on)
        await session.commit()
    return out(item)


@router.delete("/rates/{rate_id}", status_code=204)
async def delete_rate(rate_id: int, session: Session, caller: Caller):
    async with refusals():
        await _desk(session, caller).delete_rate(await find(session, TaxRate, rate_id))
        await session.commit()


# -- bills ----------------------------------------------------------------------------


@router.get("/bills")
async def list_bills(
    session: Session,
    caller: Caller,
    to_confirm: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = (
        select(Bill)
        .outerjoin(BillTax, BillTax.bill_id == Bill.id)
        .where(Bill.state != BillState.VOID)
    )
    if to_confirm:
        query = query.where(or_(BillTax.bill_id.is_(None), BillTax.is_confirmed.is_(False)))
    total, rows = await page(session, query, (Bill.billed_on.desc(), Bill.id.desc()), limit, offset)
    ids = [b.id for b in rows]
    held = {
        t.bill_id: t for t in await session.scalars(select(BillTax).where(BillTax.bill_id.in_(ids)))
    }
    return {"total": total, "items": [bill_out(b, held.get(b.id)) for b in rows]}


@router.get("/bills/{bill_id}")
async def get_bill(bill_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        bill = await desk.bill(bill_id)
        # A suggestion is worked out when somebody looks, and kept.
        item = await session.get(BillTax, bill_id) or await desk.suggest(bill)
        entries = await desk._entries_of(bill_id)
        year = await desk.year_so_far(item) if item else None
        await session.commit()
    return bill_out(bill, item) | {
        "portal": [out(e) for e in entries],
        "year": json_safe(year),
    }


@router.put("/bills/{bill_id}")
async def set_bill(bill_id: int, payload: BillTaxIn, session: Session, caller: Caller):
    """Confirm what a bill says about GST, and what was decided about TDS."""
    async with refusals():
        desk = _desk(session, caller)
        bill = await desk.bill(bill_id)
        item = await desk.set_bill(bill, payload.model_dump())
        await session.commit()
    return bill_out(bill, item)


# -- the portal's statement ------------------------------------------------------------------


@router.post("/portal")
async def read_portal(
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(max_length=300)] = "gstr2b.json",
):
    """Read the GSTR-2B JSON a person downloaded, and compare it with the bills."""
    content, _ = await read_upload(request, filename)
    async with refusals():
        report = await _desk(session, caller).read_portal(content)
        await session.commit()
    return report


@router.get("/portal")
async def list_portal(
    session: Session,
    caller: Caller,
    period: Annotated[str | None, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")] = None,
    state: PortalState | None = None,
    limit: Limit = 200,
    offset: Offset = 0,
):
    query = select(PortalEntry)
    if period:
        query = query.where(PortalEntry.period == period)
    if state:
        query = query.where(PortalEntry.state == state)
    order = (PortalEntry.period.desc(), PortalEntry.dated.desc(), PortalEntry.id)
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [out(e) for e in rows]}


@router.post("/portal/{entry_id}/settle")
async def settle_entry(entry_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        entry = await find(session, PortalEntry, entry_id)
        entry = await _desk(session, caller).settle_entry(entry, payload.reason)
        await session.commit()
    return out(entry)


@router.post("/portal/{entry_id}/reopen")
async def unsettle_entry(entry_id: int, session: Session, caller: Caller):
    async with refusals():
        entry = await find(session, PortalEntry, entry_id)
        entry = await _desk(session, caller).unsettle_entry(entry)
        await session.commit()
    return out(entry)


# -- invoices ----------------------------------------------------------------------------------


def invoice_out(item: SalesInvoice) -> dict[str, Any]:
    left = item.left if item.state == "issued" else Decimal(0)
    return out(item, gst=str(item.gst), total=str(item.total), left=str(left),
               receipts=[out(r) for r in item.receipts])  # fmt: skip


@router.get("/invoices")
async def list_invoices(
    session: Session,
    caller: Caller,
    unpaid: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
):
    if unpaid:
        rows = await service.unpaid_invoices(session)
        return {"total": len(rows), "items": [invoice_out(i) for i in rows[offset:][:limit]]}
    order = (SalesInvoice.issued_on.desc(), SalesInvoice.id.desc())
    total, rows = await page(session, select(SalesInvoice), order, limit, offset)
    return {"total": total, "items": [invoice_out(i) for i in rows]}


@router.post("/invoices", status_code=201)
async def add_invoice(payload: InvoiceIn, session: Session, caller: Caller):
    """Copy an invoice issued in the accounts. This does not issue one."""
    async with refusals():
        item = await _desk(session, caller).add_invoice(payload.model_dump())
        await session.commit()
    return invoice_out(item)


@router.post("/invoices/{invoice_id}/cancel")
async def cancel_invoice(invoice_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        item = await find(session, SalesInvoice, invoice_id)
        item = await _desk(session, caller).cancel_invoice(item, payload.reason)
        await session.commit()
    return invoice_out(item)


async def _held_invoice(session, invoice_id: int) -> SalesInvoice:
    # Held, so that two receipts cannot both be the last to fit.
    item = await session.get(SalesInvoice, invoice_id, with_for_update=True)
    if item is None:
        raise LookupError(f"No invoice {invoice_id}")
    return item


@router.post("/invoices/{invoice_id}/receipts", status_code=201)
async def receive(invoice_id: int, payload: ReceiptIn, session: Session, caller: Caller):
    """Record money that reached the bank."""
    async with refusals():
        item = await _held_invoice(session, invoice_id)
        await _desk(session, caller).receive(item, **payload.model_dump())
        await session.commit()
    return invoice_out(item)


@router.post("/invoices/{invoice_id}/receipts/{receipt_id}/undo")
async def undo_receipt(
    invoice_id: int, receipt_id: int, payload: ReasonIn, session: Session, caller: Caller
):
    async with refusals():
        item = await _held_invoice(session, invoice_id)
        item = await _desk(session, caller).undo_receipt(item, receipt_id, payload.reason)
        await session.commit()
    return invoice_out(item)


# -- TDS ------------------------------------------------------------------------------------------


@router.get("/deposits")
async def list_deposits(session: Session, caller: Caller):
    rows = await session.scalars(select(TdsDeposit).order_by(TdsDeposit.id.desc()).limit(200))
    return {"items": [out(i) for i in rows]}


@router.post("/deposits", status_code=201)
async def add_deposit(payload: DepositIn, session: Session, caller: Caller):
    """Record a challan a person paid. It settles the TDS of the bills it covers."""
    async with refusals():
        item = await _desk(session, caller).deposit(payload.model_dump())
        await session.commit()
    return out(item)


@router.post("/deposits/{deposit_id}/undo")
async def undo_deposit(deposit_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        item = await find(session, TdsDeposit, deposit_id)
        item = await _desk(session, caller).undo_deposit(item, payload.reason)
        await session.commit()
    return out(item)


@router.get("/tds-export")
async def export_tds(session: Session, caller: Caller, on: date):
    """The quarter's deductions, for the accountant's own return software."""
    first, _ = rules.quarter(on)
    content = await service.tds_csv(session, on)
    return as_download(content.encode("utf-8-sig"), f"tds-{first:%Y-%m}.csv")


# -- monthly papers -----------------------------------------------------------------------------------


async def paper_out(session, item: TaxPaper) -> dict[str, Any]:
    return out(item, approval=await approval_of(session, "tax_paper", item.id))


@router.get("/papers")
async def list_papers(session: Session, caller: Caller):
    rows = await session.scalars(
        select(TaxPaper).order_by(TaxPaper.period.desc(), TaxPaper.kind).limit(100)
    )
    return {"items": [
        out(i, content=None, questions=len(i.content["questions"])) for i in rows
    ]}  # fmt: skip


@router.post("/papers")
async def prepare_paper(payload: PaperIn, session: Session, caller: Caller):
    """Work out a month, or work it out again. A final paper stays as it is."""
    async with refusals():
        item = await _desk(session, caller).prepare(payload.kind, payload.period)
        await session.commit()
    return await paper_out(session, item)


@router.get("/papers/{paper_id}")
async def get_paper(paper_id: int, session: Session, caller: Caller):
    return await paper_out(session, await find(session, TaxPaper, paper_id))


@router.get("/papers/{paper_id}/export")
async def export_paper(paper_id: int, session: Session, caller: Caller):
    item = await find(session, TaxPaper, paper_id)
    content = service.paper_csv(item).encode("utf-8-sig")
    return as_download(content, f"{item.kind.value}-{item.period}.csv")


@router.post("/papers/{paper_id}/request-approval")
async def request_close(paper_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        request = await desk.request_close(await desk.paper(paper_id))
        await session.commit()
    return approval_out(request, caller)


@router.post("/papers/{paper_id}/close")
async def close_paper(paper_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.close(await desk.paper(paper_id))
        await session.commit()
    return await paper_out(session, item)


@router.post("/papers/{paper_id}/reopen")
async def reopen_paper(paper_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        desk = _desk(session, caller)
        item = await desk.reopen(await desk.paper(paper_id), payload.reason)
        await session.commit()
    return await paper_out(session, item)
