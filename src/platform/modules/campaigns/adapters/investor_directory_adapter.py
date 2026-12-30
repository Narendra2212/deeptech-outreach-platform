"""Anti-corruption adapter implementing InvestorDirectoryPort over Fundraising tables."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models import InvestorFirm, InvestorPerson
from src.investors.models import InvestorActivity
from src.platform.modules.campaigns.contracts import DirectoryPersonDTO
from src.sales.enums import ActivityKind, ReplyClass


def _to_reply_class(value: str) -> ReplyClass:
    mapping = {
        "interested": ReplyClass.INTERESTED,
        "question": ReplyClass.QUESTION,
        "not_now": ReplyClass.NOT_NOW,
        "out_of_office": ReplyClass.OUT_OF_OFFICE,
        "bounce": ReplyClass.BOUNCE,
        "unsubscribe": ReplyClass.UNSUBSCRIBE,
    }
    return mapping.get(value.lower(), ReplyClass.OTHER)


class SqlAlchemyInvestorDirectoryAdapter:
    """Fundraising-owned adapter shielding Campaigns from InvestorFirm/Person/Activity."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def ensure_investor(
        self,
        *,
        email: str,
        full_name: str,
        organization: str,
        role: str | None = None,
    ) -> int:
        clean_email = email.strip().lower()[:300]
        existing = await self._session.scalar(
            select(InvestorPerson).where(func.lower(InvestorPerson.work_email) == clean_email)
        )
        if existing is not None:
            return existing.id

        clean_org = (organization.strip() or "Unknown Firm")[:500]
        norm_org = clean_org.lower()
        firm = await self._session.scalar(
            select(InvestorFirm).where(
                (InvestorFirm.normalized_name == norm_org)
                | (func.lower(InvestorFirm.name) == norm_org)
            )
        )
        if firm is None:
            firm = InvestorFirm(
                name=clean_org,
                normalized_name=norm_org,
                investor_type="vc",
            )
            self._session.add(firm)
            await self._session.flush()

        clean_name = (full_name.strip() or clean_email.partition("@")[0])[:300]
        person = InvestorPerson(
            firm_id=firm.id,
            full_name=clean_name,
            normalized_name=clean_name.lower(),
            title=(role.strip()[:200] if role else None),
            work_email=clean_email,
        )
        self._session.add(person)
        await self._session.flush()
        return person.id

    async def get_investor_summary(self, person_id: int) -> DirectoryPersonDTO | None:
        person = await self._session.get(InvestorPerson, person_id)
        if person is None:
            return None
        firm = await self._session.get(InvestorFirm, person.firm_id) if person.firm_id else None
        act = await self._session.scalar(
            select(InvestorActivity)
            .where(
                InvestorActivity.person_id == person_id,
                InvestorActivity.reply_class.is_not(None),
            )
            .order_by(InvestorActivity.occurred_at.desc())
            .limit(1)
        )
        return DirectoryPersonDTO(
            person_id=person.id,
            full_name=person.full_name,
            email=person.work_email,
            organization=firm.name if firm else "—",
            role=person.title,
            last_reply_class=act.reply_class.value if act and act.reply_class else None,
            last_replied_at=act.occurred_at if act else None,
            last_reply_snippet=act.summary if act else None,
        )

    async def record_reply_activity(
        self,
        *,
        person_id: int,
        target_id: int | None,
        reply_class: str,
        snippet: str,
        occurred_at: datetime,
        actor: str = "mail_sync",
    ) -> None:
        person = await self._session.get(InvestorPerson, person_id)
        if person is None:
            return
        self._session.add(
            InvestorActivity(
                occurred_at=occurred_at,
                kind=ActivityKind.REPLY,
                firm_id=person.firm_id,
                person_id=person.id,
                target_id=target_id,
                summary=snippet,
                actor=actor,
                reply_class=_to_reply_class(reply_class),
            )
        )
        await self._session.flush()
