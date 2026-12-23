"""The records a person may pick for an agent to work on."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.identity import Principal
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    Opportunity,
)
from src.grants.models import GrantApplication, GrantSource
from src.investors.models import InvestorActivity
from src.marketing.models import ContentOutput, ContentRun, OutputState
from src.sales.models import (
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesLead,
    SalesOpportunity,
    SalesSegment,
)

SHOWN = 500

_firm_of_target = (
    select(InvestorTarget.id, InvestorFirm.name, FundraisingRound.name)
    .join(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
    .join(FundraisingRound, FundraisingRound.id == InvestorTarget.round_id)
)
#: Each gives an id and the words to show. The part before the dash is whose records they are.
_CHOICES: dict[str, tuple[str, Any]] = {
    "grant_source": ("fundraising", select(GrantSource.id, GrantSource.name)),
    "grant": ("fundraising", select(Opportunity.id, Opportunity.name)),
    "application": ("fundraising", select(GrantApplication.id, GrantApplication.programme)),
    "round": ("fundraising", select(FundraisingRound.id, FundraisingRound.name)),
    "investor": ("fundraising", select(InvestorFirm.id, InvestorFirm.name)),
    "target": ("fundraising", _firm_of_target),
    "investor_person": (
        "fundraising",
        select(InvestorPerson.id, InvestorPerson.full_name, InvestorFirm.name).outerjoin(
            InvestorFirm, InvestorFirm.id == InvestorPerson.firm_id
        ),
    ),
    "investor_reply": (
        "fundraising",
        select(InvestorActivity.id, InvestorActivity.summary).where(
            InvestorActivity.reply_class.is_not(None)
        ),
    ),
    "investor_meeting": (
        "fundraising",
        select(InvestorMeeting.id, InvestorMeeting.title).where(
            InvestorMeeting.account_id.is_(None)
        ),
    ),
    "content": (
        "marketing",
        select(ContentOutput.id, ContentRun.topic, ContentOutput.channel)
        .join(ContentRun, ContentRun.id == ContentOutput.run_id)
        .where(
            ContentOutput.state.in_([OutputState.PENDING, OutputState.FAILED, OutputState.DRAFT])
        ),
    ),
    "segment": ("sales", select(SalesSegment.id, SalesSegment.name)),
    "account": (
        "sales",
        select(SalesAccount.id, SalesAccount.name).where(SalesAccount.is_archived.is_(False)),
    ),
    "lead": (
        "sales",
        select(SalesLead.id, SalesLead.title, SalesAccount.name).join(
            SalesAccount, SalesAccount.id == SalesLead.account_id
        ),
    ),
    "contact": (
        "sales",
        select(SalesContact.id, SalesContact.full_name, SalesAccount.name).join(
            SalesAccount, SalesAccount.id == SalesContact.account_id
        ),
    ),
    "customer_reply": (
        "sales",
        select(SalesActivity.id, SalesActivity.summary).where(
            SalesActivity.reply_class.is_not(None)
        ),
    ),
    "customer_meeting": (
        "sales",
        select(InvestorMeeting.id, InvestorMeeting.title).where(
            InvestorMeeting.account_id.is_not(None)
        ),
    ),
    "deal": ("sales", select(SalesOpportunity.id, SalesOpportunity.name)),
}


async def choices(session: AsyncSession, by: Principal, kind: str) -> list[dict[str, Any]]:
    """The newest records of a kind, with words a person recognises."""
    if kind not in _CHOICES:
        raise LookupError(f"Nothing called {kind}")
    area, query = _CHOICES[kind]
    by.require(f"{area}.read")
    newest = query.selected_columns[0].desc()
    return [
        {"id": row[0], "label": ", ".join(str(v)[:80] for v in row[1:] if v)}
        for row in await session.execute(query.order_by(newest).limit(SHOWN))
    ]
