"""SQLAlchemy repository for the Grants bounded context (the ONLY layer touching ORM)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from src.grants.models import GrantApplication, GrantBudgetLine, GrantExpense, GrantState
from src.platform.errors import NotFoundError
from src.platform.modules.grants.contracts import (
    GrantApplicationEntity,
    GrantBudgetLineSummary,
    GrantBudgetSummaryEntity,
)


class SqlAlchemyGrantsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_app(row: GrantApplication) -> GrantApplicationEntity:
        return GrantApplicationEntity(
            id=row.id,
            programme=row.programme,
            funder=row.funder,
            state=row.state.value if hasattr(row.state, "value") else str(row.state),
            currency=row.currency,
            amount_requested=row.amount_requested,
            amount_awarded=row.amount_awarded,
            closes_on=row.closes_on,
            submitted_on=row.submitted_on,
            source_url=row.source_url,
        )

    async def list_applications(
        self,
        *,
        state: str | None = None,
        limit: int = 50,
        cursor: int | None = None,
    ) -> tuple[list[GrantApplicationEntity], int]:
        count_stmt = select(func.count(GrantApplication.id))
        stmt = select(GrantApplication)
        if state and state.strip():
            st_enum = GrantState(state.strip().lower())
            count_stmt = count_stmt.where(GrantApplication.state == st_enum)
            stmt = stmt.where(GrantApplication.state == st_enum)

        total = int((await self._session.scalar(count_stmt)) or 0)
        if cursor is not None:
            stmt = stmt.where(GrantApplication.id < cursor)
        rows = (
            await self._session.scalars(
                stmt.options(raiseload("*")).order_by(GrantApplication.id.desc()).limit(limit)
            )
        ).all()
        return [self._to_app(r) for r in rows], total

    async def get_budget_summary(self, application_id: int) -> GrantBudgetSummaryEntity:
        app_row = await self._session.scalar(
            select(GrantApplication)
            .options(raiseload("*"))
            .where(GrantApplication.id == application_id)
        )
        if app_row is None:
            raise NotFoundError(f"Grant application {application_id} not found.")

        lines = (
            await self._session.scalars(
                select(GrantBudgetLine)
                .where(GrantBudgetLine.application_id == application_id)
                .order_by(GrantBudgetLine.id.asc())
            )
        ).all()

        # Single GROUP BY query leveraging ix_grant_expenses_budget_line_id (zero N+1)
        spent_rows = (
            await self._session.execute(
                select(
                    GrantExpense.budget_line_id,
                    func.coalesce(func.sum(GrantExpense.amount), 0),
                )
                .where(GrantExpense.application_id == application_id)
                .group_by(GrantExpense.budget_line_id)
            )
        ).all()
        spent_by_line = {int(bl_id): Decimal(str(total)) for bl_id, total in spent_rows}

        zero = Decimal("0")
        sanctioned_total = zero
        spent_total = zero
        summaries: list[GrantBudgetLineSummary] = []
        for ln in lines:
            sanctioned = Decimal(str(ln.amount))
            spent = spent_by_line.get(ln.id, zero)
            sanctioned_total += sanctioned
            spent_total += spent
            summaries.append(
                GrantBudgetLineSummary(
                    budget_line_id=ln.id,
                    category=ln.category,
                    sanctioned_amount=sanctioned,
                    spent_amount=spent,
                    remaining_amount=sanctioned - spent,
                )
            )

        return GrantBudgetSummaryEntity(
            application_id=app_row.id,
            programme=app_row.programme,
            currency=app_row.currency,
            sanctioned_total=sanctioned_total,
            spent_total=spent_total,
            remaining_total=sanctioned_total - spent_total,
            lines=summaries,
        )
