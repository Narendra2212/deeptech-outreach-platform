"""Keeping the prepared papers, and leaving alone what a person changed."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import today
from src.config.settings import Settings
from src.core.audit import apply_changes, record
from src.core.identity import Principal
from src.core.work import notify_permission
from src.database.types import utcnow
from src.outreach.people import SYSTEM
from src.prepared.models import PaperState, PreparedPaper
from src.prepared.writers import KINDS, Desk, Period


class PaperError(ValueError):
    """Something that cannot be done with a prepared paper."""


def last_month(on: date) -> Period:
    end = on.replace(day=1) - timedelta(days=1)
    return Period(end.replace(day=1), end)


async def prepare(
    session: AsyncSession, settings: Settings, *, only: str | None = None
) -> dict[str, Any]:
    """Write last month's papers, or read the records again where nobody touched them."""
    period = last_month(today())
    counts = {"new": 0, "refreshed": 0, "kept": 0}
    for kind in KINDS.values():
        if only and kind.key != only:
            continue
        async for text in kind.write(Desk(session, settings, period)):
            item = await session.scalar(
                select(PreparedPaper)
                .where(
                    PreparedPaper.kind == kind.key,
                    PreparedPaper.subject == text.subject,
                    PreparedPaper.starts_on == period.start,
                )
                .with_for_update()
            )
            if item and item.state != PaperState.NEW:
                counts["kept"] += 1
                continue
            values = {
                "title": text.title[:500], "body": text.body, "gaps": text.gaps,
                "link": text.link, "as_of": utcnow(),
            }  # fmt: skip
            if item:
                for name, value in values.items():
                    setattr(item, name, value)
                counts["refreshed"] += 1
                await session.flush()
                continue
            item = PreparedPaper(kind=kind.key, subject=text.subject, needs=kind.needs,
                                 starts_on=period.start, ends_on=period.end, **values)  # fmt: skip
            session.add(item)
            await session.flush()
            record(session, SYSTEM, "paper.prepared", "prepared_paper", item.id,
                   {"title": {"to": item.title}})  # fmt: skip
            await notify_permission(
                session, kind.edits, kind="paper", message=f"Ready for you to finish: {item.title}",
                link=f"#/papers/{item.id}", dedupe_key=f"paper:{item.id}",
            )  # fmt: skip
            counts["new"] += 1
    return counts


def may_read(by: Principal, item: PreparedPaper) -> bool:
    return by.can(item.needs)


async def get(session: AsyncSession, by: Principal, paper_id: int, *, lock=False) -> PreparedPaper:
    item = await session.get(PreparedPaper, paper_id, with_for_update=lock or None)
    if item is None or not may_read(by, item):
        raise LookupError(f"No paper {paper_id}")
    return item


async def change(
    session: AsyncSession, by: Principal, item: PreparedPaper, values: dict[str, Any]
) -> PreparedPaper:
    """Edit the text, or say it was used or is not needed."""
    by.require(KINDS[item.kind].edits)
    if item.state in (PaperState.USED, PaperState.DISMISSED) and "body" in values:
        raise PaperError("It was already used. Open it again to change it.")
    if "body" in values and values["body"] != item.body and "state" not in values:
        values = values | {"state": PaperState.EDITED}
    if values.get("state") == PaperState.USED and "[Write:" in values.get("body", item.body):
        raise PaperError("Some parts still say [Write: …]. Fill them in or take them out first.")
    changes = apply_changes(item, values)
    if changes:
        item.updated_by = by.name
        # The text itself stays out of the log; that it changed does not.
        record(session, by, "paper.changed", "prepared_paper", item.id,
               {k: v for k, v in changes.items() if k != "body"} | {"text": {"to": "body" in changes}})  # fmt: skip
    await session.flush()
    await session.refresh(item)
    return item
