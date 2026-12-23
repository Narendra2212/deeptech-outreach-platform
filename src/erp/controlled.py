"""Submitting ERPNext documents under this platform's approvals.

In ERPNext a document is a draft until submitted; submitting is what posts to
the ledger, moves stock or commits the company. Drafts can be prepared freely.
Submitting through here takes a human approval of the draft's exact content.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.approvals import ApprovalError, ApprovalService
from src.core.audit import record
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.erp.client import ErpClient, ErpUnavailableError

#: Where the platform puts tax on an order until an accountant has decided how
#: it splits into CGST, SGST or IGST. Nothing may be posted to it.
UNCLASSIFIED_TAX = "GST To Be Classified"


@dataclass(frozen=True)
class Controlled:
    module: str
    amount_field: str | None
    party_field: str | None = None

    #: Columns shown in lists.
    fields: tuple[str, ...] = ()


CONTROLLED: dict[str, Controlled] = {
    "Sales Order": Controlled("sales", "grand_total", "customer", ("delivery_date", "status")),
    "Purchase Order": Controlled(
        "procurement", "grand_total", "supplier", ("schedule_date", "status")
    ),
    "Purchase Receipt": Controlled("inventory", "grand_total", "supplier", ("posting_date",)),
    "Stock Entry": Controlled("inventory", None, None, ("posting_date", "stock_entry_type")),
    "Delivery Note": Controlled("inventory", "grand_total", "customer", ("posting_date",)),
    "Sales Invoice": Controlled("finance", "grand_total", "customer", ("due_date", "status")),
    "Purchase Invoice": Controlled("finance", "grand_total", "supplier", ("due_date", "status")),
    "Payment Entry": Controlled("finance", "paid_amount", "party", ("posting_date", "status")),
    "Journal Entry": Controlled("finance", "total_debit", None, ("posting_date", "voucher_type")),
    "BOM": Controlled("manufacturing", "total_cost", "item", ("is_default",)),
    "Work Order": Controlled("manufacturing", None, "production_item", ("qty", "status")),
    "Quality Inspection": Controlled("manufacturing", None, "item_code", ("status", "report_date")),
}

#: Bookkeeping that changes without the document's meaning changing.
_VOLATILE = {"modified", "modified_by", "creation", "owner", "docstatus", "idx", "name"}


def action_for(doctype: str) -> str:
    return f"erp.{doctype.lower().replace(' ', '_')}.submit"


def content_of(doc: dict[str, Any]) -> dict[str, Any]:
    """Everything an approver would be agreeing to, table rows included."""
    return {
        key: (
            [content_of(row) for row in value]
            if isinstance(value, list) and all(isinstance(r, dict) for r in value)
            else value
        )
        for key, value in doc.items()
        if key not in _VOLATILE and not key.startswith("_")
    }


def summary_of(doctype: str, doc: dict[str, Any]) -> str:
    party = doc.get(CONTROLLED[doctype].party_field or "")
    return f"Submit {doctype} {doc['name']}" + (f", {party}" if party else "")


def _check(doctype: str, doc: dict[str, Any]) -> None:
    if doc["docstatus"] == 2:
        raise ApprovalError(f"{doc['name']} is cancelled")
    if doctype == "Sales Invoice" and any(
        str(row.get("account_head", "")).startswith(UNCLASSIFIED_TAX) for row in doc["taxes"]
    ):
        raise ApprovalError(
            "The GST on this invoice has not been classified. Replace it in ERPNext with the "
            "CGST, SGST or IGST your accountant confirms."
        )


async def propose(
    session: AsyncSession, erp: ErpClient, doctype: str, name: str, by: Principal
) -> ApprovalRequest:
    """Ask for approval to submit a draft as it stands now."""
    rule = CONTROLLED[doctype]
    doc = await erp.get(doctype, name)
    _check(doctype, doc)
    if doc["docstatus"] == 1:
        raise ApprovalError(f"{name} is already submitted")
    amount = doc.get(rule.amount_field) if rule.amount_field else None
    return await ApprovalService(session).request(
        action=action_for(doctype),
        permission=f"{rule.module}.approve",
        subject_type=doctype,
        subject_id=name,
        content=content_of(doc),
        summary=summary_of(doctype, doc),
        by=by,
        amount=None if amount is None else Decimal(str(amount)).quantize(Decimal("0.01")),
        currency=doc.get("currency") or doc.get("paid_from_account_currency"),
    )


async def submit(
    session: AsyncSession, erp: ErpClient, doctype: str, name: str, by: Principal
) -> dict[str, Any]:
    """Submit an approved draft. The caller commits.

    Safe to repeat. If the connection drops, ERPNext is asked what happened. If
    this process dies after submitting, the approval is still unspent and the
    next call finds the document submitted and only closes the approval.
    """
    doc = await erp.get(doctype, name)
    _check(doctype, doc)
    if doc["docstatus"] == 1:
        await _close(session, doctype, name)
        record(session, by, "erp.submitted", doctype, name)
        return doc
    await ApprovalService(session).consume(
        action=action_for(doctype), subject_type=doctype, subject_id=name, content=content_of(doc)
    )
    try:
        doc = await erp.submit(doc)
    except ErpUnavailableError:
        doc = await erp.get(doctype, name)
        if doc["docstatus"] != 1:
            raise
    record(session, by, "erp.submitted", doctype, name)
    return doc


async def _close(session: AsyncSession, doctype: str, name: str) -> None:
    """Close the approval of a document that turned out to be submitted already."""
    request = await session.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.action == action_for(doctype),
            ApprovalRequest.subject_id == name,
            ApprovalRequest.state == ApprovalState.APPROVED,
        )
        .with_for_update()
    )
    if request is None:
        raise ApprovalError(f"{name} is already submitted")
    request.state = ApprovalState.EXECUTED
