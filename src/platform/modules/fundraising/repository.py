"""SQLAlchemy repository for the Fundraising bounded context (the ONLY layer touching ORM)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.schema.fundraising import FundraisingRound, InvestorFirm, InvestorPerson
from src.platform.errors import NotFoundError
from src.platform.modules.fundraising.contracts import (
    FundraisingRoundEntity,
    InvestorFirmEntity,
    InvestorPersonEntity,
)


class SqlAlchemyFundraisingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_firm(row: InvestorFirm) -> InvestorFirmEntity:
        return InvestorFirmEntity(
            id=row.id,
            name=row.name,
            investor_type=row.investor_type,
            website=row.website,
            headquarters=row.headquarters,
            description=row.description,
            created_at=getattr(row, "created_at", None),
        )

    @staticmethod
    def _to_person(row: InvestorPerson) -> InvestorPersonEntity:
        return InvestorPersonEntity(
            id=row.id,
            firm_id=row.firm_id,
            full_name=row.full_name,
            title=row.title,
            work_email=row.work_email,
            city=row.city,
            linkedin_url=row.linkedin_url,
            created_at=getattr(row, "created_at", None),
        )

    @staticmethod
    def _to_round(row: FundraisingRound) -> FundraisingRoundEntity:
        return FundraisingRoundEntity(
            id=row.id,
            name=row.name,
            stage=str(row.stage),
            status=row.status.value if hasattr(row.status, "value") else str(row.status),
            target_amount=row.target_amount,
            currency=row.currency,
            created_at=getattr(row, "created_at", None),
        )

    async def list_firms(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorFirmEntity], int]:
        count_stmt = select(func.count(InvestorFirm.id))
        stmt = select(InvestorFirm)
        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            cond = or_(
                InvestorFirm.normalized_name.like(needle),
                InvestorFirm.website.ilike(needle),
                InvestorFirm.headquarters.ilike(needle),
            )
            count_stmt = count_stmt.where(cond)
            stmt = stmt.where(cond)

        total = int((await self._session.scalar(count_stmt)) or 0)
        if cursor is not None:
            stmt = stmt.where(InvestorFirm.id < cursor)
        rows = (await self._session.scalars(stmt.order_by(InvestorFirm.id.desc()).limit(limit))).all()
        return [self._to_firm(r) for r in rows], total

    async def create_firm(
        self,
        *,
        name: str,
        investor_type: str = "vc",
        website: str | None = None,
        headquarters: str | None = None,
        description: str | None = None,
    ) -> InvestorFirmEntity:
        clean_name = name.strip()[:500]
        row = InvestorFirm(
            name=clean_name,
            normalized_name=clean_name.lower(),
            investor_type=(investor_type.strip() or "vc")[:100],
            website=website.strip()[:500] if website else None,
            headquarters=headquarters.strip()[:300] if headquarters else None,
            description=description.strip() if description else None,
        )
        self._session.add(row)
        await self._session.flush()
        return self._to_firm(row)

    async def list_people(
        self,
        *,
        firm_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorPersonEntity], int]:
        count_stmt = select(func.count(InvestorPerson.id))
        stmt = select(InvestorPerson)
        if firm_id is not None:
            count_stmt = count_stmt.where(InvestorPerson.firm_id == firm_id)
            stmt = stmt.where(InvestorPerson.firm_id == firm_id)
        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            cond = or_(
                InvestorPerson.normalized_name.like(needle),
                InvestorPerson.work_email.ilike(needle),
                InvestorPerson.title.ilike(needle),
            )
            count_stmt = count_stmt.where(cond)
            stmt = stmt.where(cond)

        total = int((await self._session.scalar(count_stmt)) or 0)
        if cursor is not None:
            stmt = stmt.where(InvestorPerson.id < cursor)
        rows = (
            await self._session.scalars(stmt.order_by(InvestorPerson.id.desc()).limit(limit))
        ).all()
        return [self._to_person(r) for r in rows], total

    async def create_person(
        self,
        *,
        firm_id: int | None,
        full_name: str,
        work_email: str | None = None,
        title: str | None = None,
        city: str | None = None,
    ) -> InvestorPersonEntity:
        if firm_id is not None:
            firm = await self._session.get(InvestorFirm, firm_id)
            if firm is None:
                raise NotFoundError(f"Investor firm {firm_id} not found.")
        clean_name = full_name.strip()[:300]
        row = InvestorPerson(
            firm_id=firm_id,
            full_name=clean_name,
            normalized_name=clean_name.lower(),
            work_email=work_email.strip().lower()[:300] if work_email else None,
            title=title.strip()[:200] if title else None,
            city=city.strip()[:200] if city else None,
        )
        self._session.add(row)
        await self._session.flush()
        return self._to_person(row)

    async def list_rounds(
        self,
        *,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[FundraisingRoundEntity], int]:
        total = int((await self._session.scalar(select(func.count(FundraisingRound.id)))) or 0)
        stmt = select(FundraisingRound)
        if cursor is not None:
            stmt = stmt.where(FundraisingRound.id < cursor)
        rows = (
            await self._session.scalars(stmt.order_by(FundraisingRound.id.desc()).limit(limit))
        ).all()
        return [self._to_round(r) for r in rows], total
