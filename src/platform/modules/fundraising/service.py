"""Pure application service for the Fundraising bounded context (zero SQLAlchemy/FastAPI)."""

from __future__ import annotations

from src.platform.modules.fundraising.contracts import (
    FundraisingRepositoryPort,
    FundraisingRoundEntity,
    InvestorFirmEntity,
    InvestorPersonEntity,
)


class FundraisingService:
    def __init__(self, repo: FundraisingRepositoryPort) -> None:
        self._repo = repo

    async def list_firms(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorFirmEntity], int]:
        return await self._repo.list_firms(search=search, limit=limit, cursor=cursor)

    async def create_firm(
        self,
        *,
        name: str,
        investor_type: str = "vc",
        website: str | None = None,
        headquarters: str | None = None,
        description: str | None = None,
    ) -> InvestorFirmEntity:
        return await self._repo.create_firm(
            name=name,
            investor_type=investor_type,
            website=website,
            headquarters=headquarters,
            description=description,
        )

    async def list_people(
        self,
        *,
        firm_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[InvestorPersonEntity], int]:
        return await self._repo.list_people(
            firm_id=firm_id, search=search, limit=limit, cursor=cursor
        )

    async def create_person(
        self,
        *,
        firm_id: int | None,
        full_name: str,
        work_email: str | None = None,
        title: str | None = None,
        city: str | None = None,
    ) -> InvestorPersonEntity:
        return await self._repo.create_person(
            firm_id=firm_id,
            full_name=full_name,
            work_email=work_email,
            title=title,
            city=city,
        )

    async def list_rounds(
        self,
        *,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[FundraisingRoundEntity], int]:
        return await self._repo.list_rounds(limit=limit, cursor=cursor)
