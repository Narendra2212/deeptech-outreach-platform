"""Banking API: accounts, statements read in, and what each line was."""

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import func, select

from src.banking.feeds import FeedNotConfiguredError, configured
from src.banking.models import BankAccount, BankImport, BankLine, BankRule, LineState, Meaning
from src.banking.service import Banking, waiting
from src.config.settings import get_settings
from src.core.audit import json_safe
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Limit,
    Offset,
    find,
    out,
    page,
    patch_of,
    read_upload,
    refusals,
    sent,
)

router = APIRouter(prefix="/api/banking", tags=["banking"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class AccountIn(In):
    name: Name
    bank: Name
    last_digits: Annotated[str, Field(pattern=r"^\d{4}$")]
    currency: Currency = "INR"
    is_fed: bool = False
    records_payments: bool = False


class _AccountChange(AccountIn):
    is_active: bool = True


AccountPatch = patch_of(_AccountChange)


class MatchIn(In):
    kind: Annotated[str, Field(max_length=40)]
    id: int


class ExplainIn(In):
    meaning: Meaning
    note: Annotated[str, Field(max_length=500)] | None = None


class RuleIn(In):
    contains: Name
    direction: Literal["in", "out"] | None = None
    meaning: Meaning
    note: Annotated[str, Field(max_length=300)] | None = None


class SwitchIn(In):
    is_active: bool


class ReasonIn(In):
    reason: Reason


def _banking(session, caller) -> Banking:
    return Banking(session, caller, get_settings())


def _connected() -> bool:
    try:
        configured(get_settings())
    except FeedNotConfiguredError:
        return False
    return True


@router.get("/accounts")
async def list_accounts(session: Session, caller: Caller):
    items = []
    for item in await session.scalars(select(BankAccount).order_by(BankAccount.name)):
        last = await _banking(session, caller)._last(item)
        open_lines = await session.scalar(
            select(func.count(BankLine.id)).where(
                BankLine.account_id == item.id, BankLine.state == LineState.OPEN
            )
        )
        balance = str(last.balance) if last and last.balance is not None else None
        items.append(out(item, balance=balance, open_lines=open_lines))
    count, amount = await waiting(session)
    return {"items": items, "feed_connected": _connected(), "open_lines": count,
            "open_amount": str(amount)}  # fmt: skip


@router.post("/accounts", status_code=201)
async def add_account(payload: AccountIn, session: Session, caller: Caller):
    """Add an account by its last four digits. No password or full number is kept."""
    async with refusals():
        item = await _banking(session, caller).add_account(payload.model_dump())
        await session.commit()
    return out(item)


@router.patch("/accounts/{account_id}")
async def change_account(account_id: int, payload: AccountPatch, session: Session, caller: Caller):
    async with refusals():
        banking = _banking(session, caller)
        values = sent(payload, *AccountPatch.model_fields)
        item = await banking.change_account(await banking.account(account_id, lock=True), values)
        await session.commit()
    return out(item)


@router.post("/accounts/{account_id}/statements")
async def read_statement(
    account_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(max_length=300)],
    keep: bool = False,
):
    """Read a CSV or Excel statement. Without ``keep`` it only shows what would be added."""
    content, name = await read_upload(request, filename)
    async with refusals():
        banking = _banking(session, caller)
        item = await banking.account(account_id)
        report = await banking.import_file(item, filename=name, content=content, keep=keep)
        await session.commit()
    return json_safe(report)


@router.get("/accounts/{account_id}/statements")
async def list_statements(account_id: int, session: Session, caller: Caller):
    await find(session, BankAccount, account_id)
    rows = await session.scalars(
        select(BankImport)
        .where(BankImport.account_id == account_id)
        .order_by(BankImport.id.desc())
        .limit(100)
    )
    return {"items": [out(i) for i in rows]}


@router.get("/lines")
async def list_lines(
    session: Session,
    caller: Caller,
    account_id: int | None = None,
    state: LineState | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    since: date | None = None,
    until: date | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    """Statement lines, newest first. Open ones come with what they could be."""
    query = select(BankLine)
    if account_id:
        query = query.where(BankLine.account_id == account_id)
    if state:
        query = query.where(BankLine.state == state)
    if q:
        query = query.where(BankLine.description.icontains(q, autoescape=True))
    if since:
        query = query.where(BankLine.on >= since)
    if until:
        query = query.where(BankLine.on <= until)
    total, rows = await page(
        session, query, (BankLine.on.desc(), BankLine.id.desc()), limit, offset
    )
    ideas = await _banking(session, caller).suggestions(rows)
    return {"total": total, "items": [_line_out(i, ideas.get(i.id, [])) for i in rows]}


def _line_out(item: BankLine, ideas: list[dict[str, Any]] = ()) -> dict[str, Any]:
    return out(item, account=item.account.name, currency=item.account.currency,
               suggestions=list(ideas))  # fmt: skip


@router.post("/lines/{line_id}/match")
async def match_line(line_id: int, payload: MatchIn, session: Session, caller: Caller):
    """Say which record a line is. Money not recorded yet is recorded with it."""
    async with refusals():
        banking = _banking(session, caller)
        item = await banking.match(await banking.line(line_id), payload.kind, payload.id)
        await session.commit()
    return _line_out(item)


@router.post("/lines/{line_id}/explain")
async def explain_line(line_id: int, payload: ExplainIn, session: Session, caller: Caller):
    async with refusals():
        banking = _banking(session, caller)
        item = await banking.explain(await banking.line(line_id), payload.meaning, payload.note)
        await session.commit()
    return _line_out(item)


@router.post("/lines/{line_id}/reopen")
async def reopen_line(line_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        banking = _banking(session, caller)
        item = await banking.reopen(await banking.line(line_id), payload.reason)
        await session.commit()
    return _line_out(item)


@router.get("/rules")
async def list_rules(session: Session, caller: Caller):
    return {
        "items": [out(i) for i in await session.scalars(select(BankRule).order_by(BankRule.id))]
    }


@router.post("/rules", status_code=201)
async def add_rule(payload: RuleIn, session: Session, caller: Caller):
    """Explain every line with these words the same way, from now on."""
    async with refusals():
        item, count = await _banking(session, caller).add_rule(payload.model_dump())
        await session.commit()
    return out(item, explained=count)


@router.patch("/rules/{rule_id}")
async def switch_rule(rule_id: int, payload: SwitchIn, session: Session, caller: Caller):
    item = await session.get(BankRule, rule_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"No rule {rule_id}")
    item = await _banking(session, caller).switch_rule(item, payload.is_active)
    await session.commit()
    return out(item)
