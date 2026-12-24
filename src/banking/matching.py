"""Which bank line belongs to which record. Pure, so it can be tested alone.

Certain means the amount agrees to the paisa and something else does too: the
bank's reference, or the name together with the date. Anything less is only
suggested, and a person decides.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

#: A transfer can reach the statement some days after it was recorded.
DAYS = 5
_LEGAL = {"private", "pvt", "limited", "ltd", "llp", "inc", "india", "and", "the", "company", "co",
          "technologies", "technology", "services", "solutions", "enterprises", "industries",
          "payment", "bill", "invoice", "corp", "gmbh", "traders", "trading"}  # fmt: skip


@dataclass(frozen=True)
class Record:
    """Something the platform knows: money that moved, or money that is due."""

    kind: str
    id: int
    #: Signed like a bank line: money out is negative.
    amount: Decimal
    label: str
    link: str
    #: When it moved. Empty while it is only due.
    on: date | None = None
    reference: str = ""
    name: str = ""


@dataclass(frozen=True)
class Seen:
    """The part of a bank line that matters here."""

    id: int
    on: date
    amount: Decimal
    text: str


def squash(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def has_reference(line: Seen, record: Record) -> bool:
    """Whether the bank's text has the record's reference. Short ones prove nothing."""
    wanted = squash(record.reference)
    return len(wanted) >= 6 and any(c.isdigit() for c in wanted) and wanted in squash(line.text)


def has_name(line: Seen, record: Record) -> bool:
    """Whether a telling word of the name is in the bank's text."""
    words = [w for w in re.split(r"[^a-z0-9]+", record.name.lower()) if len(w) >= 4]
    telling = [w for w in words if w not in _LEGAL]
    # Banks cut long names, so the start of a word is enough.
    text = squash(line.text)
    return any(w[:8] in text for w in telling[:3])


def near(line: Seen, record: Record) -> bool:
    return record.on is not None and abs((line.on - record.on).days) <= DAYS


def fits(line: Seen, record: Record) -> bool:
    """Whether it is worth suggesting."""
    return line.amount == record.amount and (
        record.on is None or near(line, record) or has_reference(line, record)
    )


def certain(line: Seen, record: Record) -> bool:
    if line.amount != record.amount:
        return False
    if has_reference(line, record):
        return True
    return has_name(line, record) and (record.on is None or near(line, record))


def pair(lines: Sequence[Seen], records: Sequence[Record]) -> list[tuple[Seen, Record]]:
    """Pairs that are certain, and where nothing else could have been meant."""
    found: list[tuple[Seen, Record]] = []
    left_lines, left_records = list(lines), list(records)
    for test in (has_reference, certain):
        sure = {
            line.id: [r for r in left_records if line.amount == r.amount and test(line, r)]
            for line in left_lines
        }
        claimed: dict[tuple[str, int], int] = {}
        for options in sure.values():
            for r in options:
                claimed[(r.kind, r.id)] = claimed.get((r.kind, r.id), 0) + 1
        for line in list(left_lines):
            options = sure[line.id]
            if len(options) == 1 and claimed[(options[0].kind, options[0].id)] == 1:
                found.append((line, options[0]))
                left_lines.remove(line)
                left_records.remove(options[0])
    return found
