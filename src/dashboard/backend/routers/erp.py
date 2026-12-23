"""ERPNext, seen and controlled through this platform."""

from collections.abc import AsyncGenerator
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from src.config.settings import get_settings
from src.core.approvals import ApprovalError
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.core import approval_out
from src.erp import controlled
from src.erp.client import ErpClient, ErpError, ErpNotConfiguredError, ErpUnavailableError
from src.erp.handoff import Handoff
from src.sales.errors import SalesError
from src.sales.models import CustomerOrder

router = APIRouter(prefix="/api/erp", tags=["erp"])


async def connect() -> AsyncGenerator[ErpClient, None]:
    """An ERPNext connection, with its failures turned into HTTP errors."""
    try:
        async with ErpClient.from_settings(get_settings()) as client:
            yield client
    except ErpNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ErpUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ErpError as exc:
        status = 404 if exc.status == 404 else 409
        raise HTTPException(status_code=status, detail=f"ERPNext: {exc}") from exc
    except (ApprovalError, SalesError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


Erp = Annotated[ErpClient, Depends(connect, scope="function")]

#: Reports offered, and the permission each needs.
REPORTS = {
    "Trial Balance": "finance.read",
    "Profit and Loss Statement": "finance.read",
    "Balance Sheet": "finance.read",
    "Cash Flow": "finance.read",
    "Accounts Receivable": "finance.read",
    "Accounts Payable": "finance.read",
    "Stock Balance": "inventory.read",
}

#: Read-only lists of documents that are not submitted through here.
VIEWS: dict[str, tuple[str, list[str]]] = {
    "Project": ("projects", ["status", "percent_complete", "expected_end_date", "customer"]),
    "Task": ("projects", ["subject", "status", "priority", "exp_end_date", "project"]),
    "Material Request": ("procurement", ["status", "schedule_date", "material_request_type"]),
    "Supplier": ("procurement", ["supplier_name", "supplier_group", "disabled"]),
    "Item": ("inventory", ["item_name", "stock_uom", "is_stock_item", "disabled"]),
    "Bin": ("inventory", ["item_code", "warehouse", "actual_qty", "projected_qty"]),
}


def _company() -> str:
    settings = get_settings()
    return settings.erp_company or settings.company_name


def _rule(doctype: str) -> tuple[str, list[str]]:
    if doctype in controlled.CONTROLLED:
        rule = controlled.CONTROLLED[doctype]
        fields = [f for f in (rule.party_field, rule.amount_field, *rule.fields) if f]
        return rule.module, fields
    if doctype in VIEWS:
        return VIEWS[doctype]
    raise HTTPException(status_code=404, detail=f"{doctype} is not available here")


@router.get("/status")
async def status(caller: Caller):
    """Whether ERPNext is connected and answering. Never an error."""
    try:
        async with ErpClient.from_settings(get_settings()) as erp:
            await erp.get("Company", _company())
    except ErpNotConfiguredError as exc:
        return {"connected": False, "configured": False, "detail": str(exc)}
    except ErpError as exc:
        return {"connected": False, "configured": True, "detail": str(exc)}
    return {
        "connected": True,
        "configured": True,
        "company": _company(),
        "url": get_settings().erp_base_url,
        "doctypes": [
            d for d in (*controlled.CONTROLLED, *VIEWS) if caller.can(f"{_rule(d)[0]}.read")
        ],
        "controlled": list(controlled.CONTROLLED),
        "reports": [r for r, needed in REPORTS.items() if caller.can(needed)],
    }


@router.get("/documents/{doctype}")
async def list_documents(
    doctype: str,
    erp: Erp,
    caller: Caller,
    drafts_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    module, fields = _rule(doctype)
    caller.require(f"{module}.read")
    rows = await erp.list(
        doctype,
        fields=["name", "docstatus", "modified", *fields],
        filters=[["docstatus", "=", 0]] if drafts_only else None,
        limit=limit,
        start=offset,
    )
    return {"items": rows, "fields": fields}


@router.get("/documents/{doctype}/{name}")
async def get_document(doctype: str, name: str, erp: Erp, caller: Caller):
    caller.require(f"{_rule(doctype)[0]}.read")
    return await erp.get(doctype, name)


def _controlled(doctype: str) -> controlled.Controlled:
    if doctype not in controlled.CONTROLLED:
        raise HTTPException(status_code=404, detail=f"{doctype} is not submitted through here")
    return controlled.CONTROLLED[doctype]


@router.post("/documents/{doctype}/{name}/request-submit")
async def request_submit(doctype: str, name: str, erp: Erp, session: Session, caller: Caller):
    """Ask for approval to submit a draft exactly as it stands."""
    caller.require(f"{_controlled(doctype).module}.write")
    request = await controlled.propose(session, erp, doctype, name, caller)
    await session.commit()
    return approval_out(request, caller)


@router.post("/documents/{doctype}/{name}/submit")
async def submit(doctype: str, name: str, erp: Erp, session: Session, caller: Caller):
    """Submit an approved draft. Refused if it changed since the approval."""
    caller.require(f"{_controlled(doctype).module}.write")
    doc = await controlled.submit(session, erp, doctype, name, caller)
    await session.commit()
    return {"name": doc["name"], "docstatus": doc["docstatus"], "status": doc.get("status")}


@router.get("/reports/{name}")
async def report(
    name: str,
    erp: Erp,
    caller: Caller,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """An ERPNext report. The figures are its ledger's, passed on unchanged."""
    if name not in REPORTS:
        raise HTTPException(status_code=404, detail=f"No report {name}")
    caller.require(REPORTS[name])
    end = end or date.today()
    start = start or date(end.year if end.month >= 4 else end.year - 1, 4, 1)
    if start > end:
        raise HTTPException(status_code=422, detail="The start is after the end")
    filters: dict[str, Any] = {"company": _company()}
    if name.startswith("Accounts "):
        filters |= {
            "report_date": str(end),
            "ageing_based_on": "Due Date",
            "range": "30, 60, 90, 120",
        }
    elif name == "Stock Balance":
        filters |= {"from_date": str(start), "to_date": str(end)}
    elif name == "Trial Balance":
        year = await _fiscal_year(erp, start)
        filters |= {"fiscal_year": year, "from_date": str(start), "to_date": str(end)}
    else:
        filters |= {
            "filter_based_on": "Date Range",
            "period_start_date": str(start),
            "period_end_date": str(end),
            "periodicity": "Yearly",
        }
    result = await erp.report(name, filters)
    columns = [
        {"field": c["fieldname"], "label": c.get("label"), "type": c.get("fieldtype")}
        for c in result.get("columns", [])
        if isinstance(c, dict) and not c.get("hidden")
    ]
    keep = {c["field"] for c in columns} | {"indent"}
    rows = [
        {k: v for k, v in row.items() if k in keep}
        for row in result.get("result", [])
        if isinstance(row, dict) and row
    ]
    return {"name": name, "start": start, "end": end, "columns": columns, "rows": rows}


async def _fiscal_year(erp: ErpClient, day: date) -> str:
    rows = await erp.list(
        "Fiscal Year",
        fields=["name"],
        filters=[["year_start_date", "<=", str(day)], ["year_end_date", ">=", str(day)]],
        limit=1,
    )
    if not rows:
        raise HTTPException(status_code=422, detail=f"ERPNext has no financial year covering {day}")
    return rows[0]["name"]


@router.get("/overdue")
async def overdue(erp: Erp, caller: Caller):
    """Open work past its date, for whatever the caller may see."""
    today = str(date.today())
    soon = str(date.today() + timedelta(days=7))
    questions = {
        "Task": ("exp_end_date", today, [["status", "not in", ["Completed", "Cancelled"]]]),
        "Project": ("expected_end_date", soon, [["status", "=", "Open"]]),
        "Purchase Order": (
            "schedule_date",
            today,
            [["docstatus", "=", 1], ["status", "not in", ["Completed", "Closed"]]],
        ),
        "Sales Invoice": (
            "due_date",
            today,
            [["docstatus", "=", 1], ["outstanding_amount", ">", 0]],
        ),
        "Purchase Invoice": (
            "due_date",
            today,
            [["docstatus", "=", 1], ["outstanding_amount", ">", 0]],
        ),
    }
    found = {}
    for doctype, (field, limit_date, filters) in questions.items():
        module, fields = _rule(doctype)
        if caller.can(f"{module}.read"):
            found[doctype] = await erp.list(
                doctype,
                fields=["name", *dict.fromkeys([field, *fields])],
                filters=[*filters, [field, "<", limit_date]],
                order_by=f"{field} asc",
                limit=50,
            )
    return found


async def _locked_order(session, order_id: int) -> CustomerOrder:
    """The order, held so that two requests for it run one after the other."""
    order = await session.scalar(
        select(CustomerOrder).where(CustomerOrder.id == order_id).with_for_update(of=CustomerOrder)
    )
    if order is None:
        raise HTTPException(status_code=404, detail=f"No order {order_id}")
    return order


@router.post("/orders/{order_id}/handoff")
async def hand_off(order_id: int, erp: Erp, session: Session, caller: Caller):
    """Draft the Sales Order and project for a confirmed customer order."""
    caller.require("sales.write")
    order = await _locked_order(session, order_id)
    links = await Handoff(session, erp, caller, _company()).order(order)
    await session.commit()
    return links


@router.post("/orders/{order_id}/plan-supply")
async def plan_supply(order_id: int, erp: Erp, session: Session, caller: Caller):
    """Work out shortages for an order and draft a purchase request for them."""
    caller.require("procurement.write")
    order = await _locked_order(session, order_id)
    plan = await Handoff(session, erp, caller, _company()).plan_supply(order)
    await session.commit()
    return plan
