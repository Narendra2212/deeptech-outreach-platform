"""Anti-corruption adapter implementing ContactDirectoryPort over CRM tables."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.platform.modules.campaigns.contracts import DirectoryPersonDTO
from src.platform.utils.domain import normalize_domain
from src.sales.enums import ActivityKind, ReplyClass
from src.sales.models import SalesAccount, SalesActivity, SalesContact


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


_FREEMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.in",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "proton.me",
        "protonmail.com",
        "rediffmail.com",
    }
)


class SqlAlchemyCrmDirectoryAdapter:
    """CRM-owned adapter shielding Campaigns from SalesAccount/SalesContact/SalesActivity."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def ensure_contact(
        self,
        *,
        email: str,
        full_name: str,
        organization: str,
        role: str | None = None,
    ) -> int:
        clean_email = email.strip().lower()[:320]
        existing = await self._session.scalar(
            select(SalesContact).where(func.lower(SalesContact.email) == clean_email)
        )
        if existing is not None:
            return existing.id

        clean_org = (organization.strip() or "Unknown Organization")[:300]
        norm_org = clean_org.lower()
        raw_domain = normalize_domain(clean_email.partition("@")[2])
        domain = raw_domain[:253] if (raw_domain and raw_domain not in _FREEMAIL_DOMAINS) else None

        if domain:
            account = await self._session.scalar(
                select(SalesAccount).where(
                    (func.lower(SalesAccount.domain) == domain)
                    | (SalesAccount.normalized_name == norm_org)
                )
            )
        else:
            account = await self._session.scalar(
                select(SalesAccount).where(SalesAccount.normalized_name == norm_org)
            )

        if account is None:
            account = SalesAccount(
                name=clean_org,
                normalized_name=norm_org,
                domain=domain,
                evidence="excel_import",
            )
            self._session.add(account)
            await self._session.flush()

        contact = SalesContact(
            account_id=account.id,
            full_name=(full_name.strip() or clean_email.partition("@")[0])[:200],
            title=(role.strip()[:200] if role else None),
            email=clean_email,
            evidence="excel_import",
        )
        self._session.add(contact)
        await self._session.flush()
        return contact.id

    async def get_contact_summary(self, contact_id: int) -> DirectoryPersonDTO | None:
        contact = await self._session.get(SalesContact, contact_id)
        if contact is None:
            return None
        acc = await self._session.get(SalesAccount, contact.account_id)
        act = await self._session.scalar(
            select(SalesActivity)
            .where(
                SalesActivity.contact_id == contact_id,
                SalesActivity.reply_class.is_not(None),
            )
            .order_by(SalesActivity.occurred_at.desc())
            .limit(1)
        )
        return DirectoryPersonDTO(
            person_id=contact.id,
            full_name=contact.full_name,
            email=contact.email,
            organization=acc.name if acc else "—",
            role=contact.title,
            last_reply_class=act.reply_class.value if act and act.reply_class else None,
            last_replied_at=act.occurred_at if act else None,
            last_reply_snippet=act.summary if act else None,
        )

    async def record_reply_activity(
        self,
        *,
        contact_id: int,
        lead_id: int | None,
        reply_class: str,
        snippet: str,
        occurred_at: datetime,
        actor: str = "mail_sync",
    ) -> None:
        contact = await self._session.get(SalesContact, contact_id)
        if contact is None:
            return
        self._session.add(
            SalesActivity(
                occurred_at=occurred_at,
                kind=ActivityKind.REPLY,
                account_id=contact.account_id,
                contact_id=contact.id,
                lead_id=lead_id,
                summary=snippet,
                actor=actor,
                reply_class=_to_reply_class(reply_class),
            )
        )
        await self._session.flush()
