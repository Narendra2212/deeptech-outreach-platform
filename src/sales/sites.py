"""What a customer needs, and whether the site allows it."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import today
from src.core.audit import apply_changes, record
from src.core.identity import Principal
from src.sales.enums import ActivityKind, Feasibility, SiteOutcome
from src.sales.errors import SalesError
from src.sales.models import SalesOpportunity, SiteAssessment
from src.sales.pipeline import Pipeline

#: What has to be known before anyone says whether a site is suitable.
NEEDED = {
    "assessed_on": "the date of the visit",
    "assessor": "who made the assessment",
    "structure": "the structure",
    "height_m": "its height",
    "access_note": "how it is reached",
    "hazards": "the hazards, or that none were found",
    "airspace_note": "whether flying is allowed there",
    "airspace_source": "the source for that",
}


class Sites:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    async def save(self, item: Any, values: dict[str, Any], what: str) -> Any:
        if isinstance(item, SiteAssessment) and item.outcome:
            raise SalesError("This assessment is finished. Start a new one if things changed.")
        new = item.id is None
        if new:
            for key, value in values.items():
                setattr(item, key, value)
            self.session.add(item)
            changes = {}
        else:
            changes = apply_changes(item, values)
        await self.session.flush()
        record(
            self.session,
            self.by,
            f"{what}.{'added' if new else 'saved'}",
            item.__tablename__,
            item.id,
            changes,
        )
        return item

    async def finish(self, item: SiteAssessment, outcome: SiteOutcome, note: str) -> SiteAssessment:
        """Conclude, once everything needed for a conclusion is recorded."""
        if item.outcome:
            raise SalesError("This assessment is already finished")
        missing = [words for key, words in NEEDED.items() if getattr(item, key) in (None, "")]
        if missing:
            raise SalesError(f"Record first: {', '.join(missing)}")
        if item.assessed_on > today():
            raise SalesError("The visit has not happened yet")
        item.outcome, item.outcome_note, item.concluded_by = outcome, note, self.by.name
        opportunity = await self.session.get(SalesOpportunity, item.opportunity_id or 0)
        if opportunity:
            await Pipeline(self.session, self.by).update_opportunity(
                opportunity,
                {
                    "feasibility": {
                        SiteOutcome.SUITABLE: Feasibility.FEASIBLE,
                        SiteOutcome.WITH_CONDITIONS: Feasibility.FEASIBLE_WITH_WORK,
                        SiteOutcome.NOT_SUITABLE: Feasibility.NOT_FEASIBLE,
                    }[outcome],
                    "feasibility_note": f"{item.site_name}: {note}",
                },
            )
        Pipeline(self.session, self.by).log(
            item.account_id,
            ActivityKind.SITE_SURVEY,
            f"{item.site_name}: {outcome.value.replace('_', ' ')}. {note}",
            opportunity_id=item.opportunity_id,
        )
        await self.session.flush()
        record(
            self.session,
            self.by,
            "site.concluded",
            item.__tablename__,
            item.id,
            {"outcome": {"to": outcome}},
            note,
        )
        return item
