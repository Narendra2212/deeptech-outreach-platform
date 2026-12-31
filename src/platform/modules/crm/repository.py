"""SQLAlchemy repository for the CRM bounded context (the ONLY layer touching ORM)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.platform.errors import ConflictError, NotFoundError
from src.platform.modules.crm.contracts import AccountEntity, ContactEntity
from src.platform.utils.domain import normalize_domain
from src.sales.models import SalesAccount, SalesContact


class SqlAlchemyCrmRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_account(row: SalesAccount) -> AccountEntity:
        return AccountEntity(
            id=row.id,
            name=row.name,
            domain=row.domain,
            industry=row.industry,
            city=row.city,
            country=row.country,
            kind=row.kind.value if hasattr(row.kind, "value") else str(row.kind),
            created_at=getattr(row, "created_at", None),
        )

    @staticmethod
    def _to_contact(row: SalesContact) -> ContactEntity:
        return ContactEntity(
            id=row.id,
            account_id=row.account_id,
            full_name=row.full_name,
            email=row.email,
            title=row.title,
            phone=row.phone,
            linkedin_url=row.linkedin_url,
            created_at=getattr(row, "created_at", None),
        )

    async def list_accounts(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[AccountEntity], int]:
        count_stmt = select(func.count(SalesAccount.id)).where(SalesAccount.is_archived.is_(False))
        stmt = select(SalesAccount).where(SalesAccount.is_archived.is_(False))

        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            cond = or_(
                SalesAccount.normalized_name.like(needle),
                SalesAccount.domain.ilike(needle),
                SalesAccount.industry.ilike(needle),
            )
            count_stmt = count_stmt.where(cond)
            stmt = stmt.where(cond)

        total = int((await self._session.scalar(count_stmt)) or 0)
        if cursor is not None:
            stmt = stmt.where(SalesAccount.id < cursor)
        rows = (await self._session.scalars(stmt.order_by(SalesAccount.id.desc()).limit(limit))).all()
        return [self._to_account(r) for r in rows], total

    async def create_account(
        self,
        *,
        name: str,
        domain: str | None = None,
        industry: str | None = None,
        city: str | None = None,
        country: str | None = None,
    ) -> AccountEntity:
        norm_domain = normalize_domain(domain) if domain else None
        if norm_domain:
            exists = await self._session.scalar(
                select(SalesAccount.id).where(func.lower(SalesAccount.domain) == norm_domain)
            )
            if exists is not None:
                raise ConflictError(f"An account with domain '{norm_domain}' already exists.")
        row = SalesAccount(
            name=name.strip()[:300],
            normalized_name=name.strip().lower()[:300],
            domain=norm_domain[:253] if norm_domain else None,
            industry=industry.strip()[:200] if industry else None,
            city=city.strip()[:100] if city else None,
            country=country.strip()[:100] if country else None,
        )
        self._session.add(row)
        await self._session.flush()
        return self._to_account(row)

    async def list_contacts(
        self,
        *,
        account_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[ContactEntity], int]:
        count_stmt = select(func.count(SalesContact.id))
        stmt = select(SalesContact)

        if account_id is not None:
            count_stmt = count_stmt.where(SalesContact.account_id == account_id)
            stmt = stmt.where(SalesContact.account_id == account_id)
        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            cond = or_(
                SalesContact.full_name.ilike(needle),
                SalesContact.email.ilike(needle),
                SalesContact.title.ilike(needle),
            )
            count_stmt = count_stmt.where(cond)
            stmt = stmt.where(cond)

        total = int((await self._session.scalar(count_stmt)) or 0)
        if cursor is not None:
            stmt = stmt.where(SalesContact.id < cursor)
        rows = (await self._session.scalars(stmt.order_by(SalesContact.id.desc()).limit(limit))).all()
        return [self._to_contact(r) for r in rows], total

    async def create_contact(
        self,
        *,
        account_id: int,
        full_name: str,
        email: str | None = None,
        title: str | None = None,
        phone: str | None = None,
    ) -> ContactEntity:
        acc = await self._session.get(SalesAccount, account_id)
        if acc is None:
            raise NotFoundError(f"Sales account {account_id} not found.")
        clean_email = email.strip().lower()[:320] if email else None
        if clean_email:
            dup = await self._session.scalar(
                select(SalesContact.id).where(
                    SalesContact.account_id == account_id,
                    func.lower(SalesContact.email) == clean_email,
                )
            )
            if dup is not None:
                raise ConflictError(
                    f"Contact '{clean_email}' already exists on account {account_id}."
                )
        row = SalesContact(
            account_id=account_id,
            full_name=full_name.strip()[:200],
            email=clean_email,
            title=title.strip()[:200] if title else None,
            phone=phone.strip()[:40] if phone else None,
        )
        self._session.add(row)
        await self._session.flush()
        return self._to_contact(row)
