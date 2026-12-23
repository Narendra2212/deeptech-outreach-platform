"""People we know on both sides, and how long it has been since anyone wrote or met."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import TERMINAL_TARGET_STAGES
from src.core.identity import Principal
from src.database.models import InvestorFirm, InvestorPerson, InvestorTarget
from src.database.types import utcnow
from src.grants.models import GrantApplication
from src.investors.models import InvestorActivity
from src.sales.enums import LeadStage, OpportunityStage
from src.sales.models import SalesAccount, SalesActivity, SalesContact, SalesLead, SalesOpportunity

_WORKED = [LeadStage.CONVERTED, LeadStage.LOST, LeadStage.NURTURE, LeadStage.DISCOVERED]


async def quiet(
    session: AsyncSession, by: Principal, *, days: int, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Relationships in progress with no contact for a while, longest first."""
    before = (now or utcnow()) - timedelta(days=days)
    found = []
    if by.can("fundraising.read"):
        last = (
            select(InvestorActivity.firm_id, func.max(InvestorActivity.occurred_at).label("at"))
            .where(InvestorActivity.firm_id.is_not(None))
            .group_by(InvestorActivity.firm_id)
            .subquery()
        )
        rows = await session.execute(
            select(InvestorTarget.id, InvestorFirm.name, last.c.at)
            .join(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
            .join(last, last.c.firm_id == InvestorFirm.id)
            .where(InvestorTarget.stage.not_in(TERMINAL_TARGET_STAGES), last.c.at < before)
        )
        found += [
            {"side": "fundraising", "name": n, "last_at": at, "link": f"#/fundraising/targets/{i}"}
            for i, n, at in rows
        ]
    if by.can("sales.read"):
        last = (
            select(SalesActivity.account_id, func.max(SalesActivity.occurred_at).label("at"))
            .group_by(SalesActivity.account_id)
            .subquery()
        )
        rows = await session.execute(
            select(SalesAccount.id, SalesAccount.name, last.c.at)
            .join(last, last.c.account_id == SalesAccount.id)
            .where(
                last.c.at < before,
                SalesAccount.is_archived.is_(False),
                select(SalesLead.id)
                .where(SalesLead.account_id == SalesAccount.id, SalesLead.stage.not_in(_WORKED))
                .exists()
                | select(SalesOpportunity.id)
                .where(
                    SalesOpportunity.account_id == SalesAccount.id,
                    SalesOpportunity.stage.not_in(
                        [OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE]
                    ),
                )
                .exists(),
            )
        )
        found += [
            {"side": "sales", "name": n, "last_at": at, "link": f"#/sales/accounts/{i}"}
            for i, n, at in rows
        ]
    return sorted(found, key=lambda r: r["last_at"])


async def pipeline_lines(session: AsyncSession, by: Principal) -> list[str]:
    """How many records stand at each stage, for the sides the caller may see."""
    lines = []

    async def count(title: str, column: Any) -> None:
        rows = await session.execute(select(column, func.count()).group_by(column))
        told = ", ".join(f"{n} {stage.value.replace('_', ' ')}" for stage, n in rows)
        lines.append(f"{title}: {told or 'none'}")

    if by.can("fundraising.read"):
        await count("Investors", InvestorTarget.stage)
        await count("Grant applications", GrantApplication.state)
    if by.can("sales.read"):
        await count("Leads", SalesLead.stage)
        await count("Deals", SalesOpportunity.stage)
    return lines


async def contacts(
    session: AsyncSession, by: Principal, query: str | None = None, *, limit: int = 200
) -> list[dict[str, Any]]:
    """Everyone we know, from both sides, as far as the caller may see.

    The two sides keep their own records, because what may be said to an
    investor and to a customer differs. This is the one list over both.
    """
    found: list[dict[str, Any]] = []

    def wanted(statement: Any, *columns: Any) -> Any:
        if query:
            like = [c.icontains(query, autoescape=True) for c in columns]
            condition = like[0]
            for more in like[1:]:
                condition = condition | more
            statement = statement.where(condition)
        return statement.limit(limit)

    if by.can("fundraising.read"):
        rows = await session.execute(
            wanted(
                select(InvestorPerson, InvestorFirm.name)
                .outerjoin(InvestorFirm, InvestorFirm.id == InvestorPerson.firm_id)
                .order_by(InvestorPerson.full_name),
                InvestorPerson.full_name, InvestorPerson.work_email, InvestorFirm.name,
            )
        )  # fmt: skip
        found += [
            {
                "side": "investor", "name": p.full_name, "title": p.title, "organisation": firm,
                "email": p.work_email,
                "link": f"#/fundraising/investors/{p.firm_id}" if p.firm_id else None,
            }
            for p, firm in rows
        ]  # fmt: skip
    if by.can("sales.read"):
        rows = await session.execute(
            wanted(
                select(SalesContact, SalesAccount.name)
                .join(SalesAccount, SalesAccount.id == SalesContact.account_id)
                .order_by(SalesContact.full_name),
                SalesContact.full_name, SalesContact.email, SalesAccount.name,
            )
        )  # fmt: skip
        found += [
            {
                "side": "customer", "name": c.full_name, "title": c.title, "organisation": account,
                "email": c.email, "link": f"#/sales/accounts/{c.account_id}",
            }
            for c, account in rows
        ]  # fmt: skip
    sides: dict[str, set[str]] = {}
    for row in found:
        if row["email"]:
            sides.setdefault(row["email"].lower(), set()).add(row["side"])
    for row in found:
        # The same address on both sides: worth knowing before either writes.
        row["on_both_sides"] = len(sides.get((row["email"] or "").lower(), ())) > 1
    return sorted(found, key=lambda r: r["name"].lower())[:limit]
