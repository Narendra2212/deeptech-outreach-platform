"""What may be said about us, and checking that a quotation really stands where it should."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_engine.agents.thinker import plain
from src.company.profile import CATALOGUE, load_profile
from src.config.settings import Settings
from src.database.models import FundraisingRound
from src.outreach.assistant import ABOUT_US, _flat
from src.projects.models import Milestone
from src.sales.outreach import verified_claims
from src.utils.site import Page

#: The AI's own words for what nobody has told it.
GAP = "[NEEDS INPUT: {}]"
GAP_RE = re.compile(r"\[NEEDS INPUT:\s*([^\]]+)\]")
#: Shorter than this, a quotation could stand anywhere by chance.
SHORTEST = 12


def stands_on(quote: str, pages: list[Page]) -> str | None:
    """The page these exact words stand on, or None."""
    flat = _flat(quote)
    if len(flat) < SHORTEST:
        return None
    return next((p.url for p in pages if flat in _flat(p.text)), None)


def says(text: str, word: str) -> bool:
    """Whether the word itself stands in the text, not only inside another word."""
    word = re.escape(_flat(word))
    return bool(word) and bool(re.search(rf"(?<![\w-]){word}(?!\w)", _flat(text)))


def _said(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return "; ".join(
            ", ".join(f"{k} {v}" for k, v in i.items()) if isinstance(i, dict) else str(i)
            for i in value
        )
    return str(value).replace("_", " ")


async def our_facts(
    session: AsyncSession, settings: Settings, round_: FundraisingRound | None = None
) -> list[dict[str, Any]]:
    """Everything recorded about us that a writer may use, and whether it was verified.

    Plans and assumptions in the company profile are left out: they are not facts.
    """
    sheet = [{"fact": fact, "verified": True, "from": "how we describe ourselves"}
             for fact in ABOUT_US]  # fmt: skip
    profile = await load_profile(session, settings)
    for key, (label, _, _) in CATALOGUE.items():
        known = profile.get(key)
        if known is not None and known.value not in (None, "", []):
            sheet.append(
                {
                    "fact": f"{label}: {_said(known.value)}",
                    "verified": known.verified,
                    "from": "the company profile",
                }
            )
    for claim in await verified_claims(session):
        sheet.append({"fact": claim, "verified": True, "from": "verified product statements"})
    for note in await session.scalars(
        select(Milestone.investor_note).where(
            Milestone.investor_cleared_by.is_not(None), Milestone.investor_note.is_not(None)
        )
    ):
        sheet.append({"fact": note, "verified": True, "from": "milestones cleared for investors"})
    if round_ is not None:
        sheet += [
            {"fact": fact, "verified": True, "from": "the round"} for fact in round_facts(round_)
        ]
    return sheet


def round_facts(round_: FundraisingRound) -> list[str]:
    """The round in words. The valuation we assume is ours alone and is left out."""
    money = f"{round_.currency} {{:,.0f}}"
    said = [f"Round: {round_.name}, {_said(round_.stage.value)}"]
    if round_.target_amount:
        said.append(f"Amount we are raising: {money.format(round_.target_amount)}")
    if round_.minimum_check:
        said.append(f"Smallest investment: {money.format(round_.minimum_check)}")
    if round_.maximum_check:
        said.append(f"Largest investment: {money.format(round_.maximum_check)}")
    if round_.instrument and round_.instrument != "undecided":
        said.append(f"Instrument: {_said(round_.instrument)}")
    if round_.sectors:
        said.append(f"Sectors: {', '.join(round_.sectors)}")
    if round_.country:
        said.append(f"Country: {round_.country}")
    if round_.thesis:
        said.append(f"Why invest, in our words: {round_.thesis}")
    said += [
        f"Use of funds: {u['purpose']}, {round_.currency} {u['amount']}"
        for u in round_.use_of_funds or []
    ]
    return said


def texts(value: Any, most: int, limit: int = 400) -> list[str]:
    """A list of short texts from a model's answer, whatever else it put there."""
    if not isinstance(value, list):
        return []
    return [t for v in value if isinstance(v, str) and (t := plain(v, limit))][:most]


def items_of(value: Any, most: int) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)][:most] if isinstance(value, list) else []
