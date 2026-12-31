"""Pure application service for the CRM bounded context (zero SQLAlchemy/FastAPI)."""

from __future__ import annotations

from src.platform.modules.crm.contracts import AccountEntity, ContactEntity, CrmRepositoryPort


class CrmService:
    def __init__(self, repo: CrmRepositoryPort) -> None:
        self._repo = repo

    async def list_accounts(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[AccountEntity], int]:
        return await self._repo.list_accounts(search=search, limit=limit, cursor=cursor)

    async def create_account(
        self,
        *,
        name: str,
        domain: str | None = None,
        industry: str | None = None,
        city: str | None = None,
        country: str | None = None,
    ) -> AccountEntity:
        return await self._repo.create_account(
            name=name, domain=domain, industry=industry, city=city, country=country
        )

    async def list_contacts(
        self,
        *,
        account_id: int | None = None,
        search: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[ContactEntity], int]:
        return await self._repo.list_contacts(
            account_id=account_id, search=search, limit=limit, cursor=cursor
        )

    async def create_contact(
        self,
        *,
        account_id: int,
        full_name: str,
        email: str | None = None,
        title: str | None = None,
        phone: str | None = None,
    ) -> ContactEntity:
        return await self._repo.create_contact(
            account_id=account_id,
            full_name=full_name,
            email=email,
            title=title,
            phone=phone,
        )
