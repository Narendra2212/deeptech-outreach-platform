"""Tenders: reading them, matching them to what Aerora can prove, deciding.

Nothing here submits a bid. A submission happens on the buyer's portal, by a
person, and is then recorded with its evidence.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import record
from src.core.identity import Principal
from src.grants.extraction import extract_deadline, extract_funding_range
from src.sales.enums import Met, TenderState
from src.sales.errors import SalesError
from src.sales.models import Tender

#: Field, and the labels tender notices commonly put in front of it.
_LABELS: tuple[tuple[str, str, str], ...] = (
    ("emd_amount", "money", r"earnest money( deposit)?|\bemd\b"),
    ("tender_fee", "money", r"(tender|bid|document|processing) (fee|cost)|cost of (the )?tender"),
    ("estimated_value", "money", r"(estimated|tender|contract) (value|cost)"),
    ("clarification_by", "date", r"clarification|pre[- ]?bid quer"),
    (
        "closes_on",
        "date",
        r"(bid|tender|submission).{0,20}(end|closing|due|last|submission) date|"
        r"last date|closing date|due date",
    ),
    ("reference", "text", r"(tender|bid|nit|enquiry|rfp|reference) (no|number|id|ref)\b\.?"),
    ("buyer", "text", r"(organi[sz]ation|tendering authority|buyer|issued by)( name)?"),
    ("submission_route", "text", r"(mode of|submission) (submission|mode|address)|portal"),
)


def extract_fields(text: str) -> dict[str, dict[str, Any]]:
    """Suggest field values, each with the line it was read from.

    Only labelled lines are read. A figure nobody labelled is left for a person
    rather than guessed at. The text is untrusted: it is matched, never run or
    followed.
    """
    found: dict[str, dict[str, Any]] = {}
    for line in (raw.strip() for raw in text.splitlines()):
        if not line or len(line) > 1000:
            continue
        for field, kind, label in _LABELS:
            match = re.search(label, line, re.IGNORECASE)
            if field in found or not match:
                continue
            rest = line[match.end() :].strip(" :-\t|")
            value: Any = None
            if kind == "money":
                low, high, currency = extract_funding_range(rest)
                value = high if low == high and currency == "INR" else None
            elif kind == "date":
                value, _ = extract_deadline(f"deadline: {rest}")
            elif 2 < len(rest) <= 200:
                value = rest
            if value is not None:
                found[field] = {"value": value, "line": line}
                break
    return found


def assess(tender: Tender, today: date | None = None) -> dict[str, Any]:
    """Bid or no-bid, from evidence. Not knowing is never treated as meeting it."""
    today = today or date.today()
    # A certificate has to be valid when the bid closes, not just now.
    day = max(today, tender.closes_on) if tender.closes_on else today
    checks = [
        {
            "id": r.id,
            "kind": r.kind,
            "text": r.text,
            "is_mandatory": r.is_mandatory,
            "met": r.met_on(day),
            "capability": r.capability.name if r.capability else None,
            "evidence": r.capability.evidence if r.capability else None,
        }
        for r in tender.requirements
    ]
    mandatory = [c for c in checks if c["is_mandatory"]]
    failed = [c["text"] for c in mandatory if c["met"] == Met.NO]
    unknown = [c["text"] for c in mandatory if c["met"] == Met.UNKNOWN]
    closed = tender.closes_on is not None and tender.closes_on < today

    if closed:
        verdict, reason = "no_bid", f"Closed on {tender.closes_on:%d %B %Y}"
    elif failed:
        verdict, reason = "no_bid", f"{len(failed)} mandatory requirement(s) not met"
    elif not mandatory:
        verdict, reason = "undetermined", "No mandatory requirements have been recorded"
    elif unknown:
        verdict, reason = "undetermined", f"{len(unknown)} mandatory requirement(s) not established"
    elif tender.closes_on is None:
        verdict, reason = "undetermined", "The closing date is not recorded"
    else:
        verdict, reason = "can_bid", "Every mandatory requirement is met by verified evidence"
    cash = sum((x for x in (tender.emd_amount, tender.tender_fee) if x), Decimal(0))
    return {
        "verdict": verdict,
        "reason": reason,
        "days_left": (tender.closes_on - today).days if tender.closes_on else None,
        "cash_needed_to_bid": str(cash),
        "currency": tender.currency,
        "not_met": failed,
        "not_established": unknown,
        "requirements": checks,
    }


_MOVES = {
    TenderState.IDENTIFIED: {TenderState.ASSESSED, TenderState.NOT_BIDDING},
    TenderState.ASSESSED: {TenderState.BIDDING, TenderState.NOT_BIDDING},
    TenderState.BIDDING: {TenderState.SUBMITTED, TenderState.NOT_BIDDING},
    TenderState.SUBMITTED: {TenderState.AWARDED, TenderState.NOT_AWARDED},
}
#: These commit the company or say something was done in its name.
_NEEDS_APPROVER = {TenderState.BIDDING, TenderState.SUBMITTED}


async def move(
    session: AsyncSession, tender: Tender, state: TenderState, note: str, by: Principal
) -> Tender:
    if state not in _MOVES.get(tender.state, set()):
        raise SalesError(f"A tender that is {tender.state} cannot become {state}")
    if not note.strip():
        raise SalesError("Record the reason or the evidence")
    if state in _NEEDS_APPROVER:
        by.require("sales.approve")
    if state == TenderState.BIDDING and (verdict := assess(tender))["verdict"] != "can_bid":
        raise SalesError(f"Cannot decide to bid: {verdict['reason']}")
    before, tender.state = tender.state, state
    if state in (TenderState.AWARDED, TenderState.NOT_AWARDED):
        tender.award_information = note
    record(
        session, by, "tender.state", "tender", tender.id,
        {"state": {"from": before, "to": state}}, note,
    )  # fmt: skip
    await session.flush()
    return tender
