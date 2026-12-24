"""Reading dates, amounts and promises out of text, for a person to check.

Plain patterns, no language model. Everything found comes with the words it was
found in, and nothing here is saved: it fills in a form somebody then checks.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_PDF_PAGES = 150
#: A longer text is not searched further.
MOST_TEXT = 400_000


class ReadingError(ValueError):
    """The file cannot be read."""


def pdf_text(content: bytes) -> str:
    """The text of a PDF. A scanned one has none, and says so."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    if not content.startswith(b"%PDF"):
        raise ReadingError("This file is not a PDF")
    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ReadingError(f"The PDF has more than {MAX_PDF_PAGES} pages")
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except ReadingError:
        raise
    except (PyPdfError, ValueError, KeyError, RecursionError) as exc:
        raise ReadingError("The PDF could not be read") from exc
    if len(text.strip()) < 20:
        raise ReadingError("The PDF has no text in it; it may be a scan. Type in what it says.")
    return text


# -- dates ---------------------------------------------------------------------------

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = re.compile(
    rf"\b(?:(\d{{4}})-(\d{{2}})-(\d{{2}})"
    rf"|(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{4}}|\d{{2}})"
    rf"|(\d{{1,2}})(?:st|nd|rd|th)?[\s-]+(?:day\s+of\s+)?({_MONTH})[\s,.-]+(\d{{4}}|\d{{2}})"
    rf"|({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}}))\b",
    re.I,
)
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _day(match: re.Match) -> date | None:
    """Day before month, as written in India."""
    g = match.groups()
    if g[0]:
        year, month, day = g[0], int(g[1]), g[2]
    elif g[3]:
        day, month, year = g[3], int(g[4]), g[5]
    elif g[6]:
        day, month, year = g[6], _MONTHS.index(g[7][:3].lower()) + 1, g[8]
    else:
        month, day, year = _MONTHS.index(g[9][:3].lower()) + 1, g[10], g[11]
    year = int(year) + (2000 if len(year) == 2 else 0)
    try:
        return date(year, month, int(day)) if 1990 <= year <= 2100 else None
    except ValueError:
        return None


def dates_in(text: str) -> list[tuple[date, int, int]]:
    return [(d, m.start(), m.end()) for m in _DATE.finditer(text) if (d := _day(m))]


def _around(text: str, start: int, end: int, width: int = 120) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - width) : end + 40]).strip()


#: What a date is, from the words before it. The most telling come first.
_MEANS = (
    ("notice_by", r"notice\s+(?:must|shall|should|is\s+to)\b[^.]*|not\s+later\s+than"),
    ("expires_on", r"expir\w*|valid\s+(?:up\s*to|until|till|through)|validity|terminat\w*|"
                   r"(?:until|till|ending\s+on|end\s+date)|remain\w*\s+in\s+force"),
    ("starts_on", r"effective\s+(?:date|from|as\s+of)|with\s+effect\s+from|w\.?e\.?f\.?|"
                  r"commenc\w*|valid\s+from|start\s+date|date\s+of\s+(?:issue|registration)"),
    ("signed_on", r"signed\s+(?:on|at)|executed\s+(?:on|at)|dated|entered\s+into\s+on|"
                  r"made\s+(?:on|at)|this\s+(?:the\s+)?$"),
)  # fmt: skip


def paper_dates(text: str) -> dict[str, dict[str, Any]]:
    """Dates a company document may carry, each with the words around it."""
    text = text[:MOST_TEXT]
    found: dict[str, dict[str, Any]] = {}
    last = 0
    for day, start, end in dates_in(text):
        # Words before an earlier date speak of that date.
        before = text[max(last, start - 90) : start]
        last = end
        best = max(
            (
                (m.end(), key)
                for key, words in _MEANS
                for m in re.finditer(rf"\b(?:{words})", before, re.I)
            ),
            default=None,
        )
        if best and best[1] not in found:
            found[best[1]] = {"value": day, "from": _around(text, start, end)}
    if re.search(r"automatic(?:ally)?\s+renew|renew\w*\s+automatically|auto-renew", text, re.I):
        words = re.search(r"automatic(?:ally)?\s+renew|renew\w*\s+automatically|auto-renew",
                          text, re.I)  # fmt: skip
        found["renews_itself"] = {"value": True, "from": _around(text, *words.span())}
    return found


# -- bills ---------------------------------------------------------------------------

_AMOUNT = r"(?:inr|rs\.?|₹|usd|eur|\$|€)?\s*((?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?)(?![\d%])"
_TOTAL = (
    r"grand\s+total", r"(?:total\s+)?amount\s+(?:payable|due)", r"(?:net|total)\s+payable",
    r"invoice\s+(?:total|value)", r"total\s+amount(?:\s+after\s+tax)?", r"balance\s+due",
    r"total\s*(?:\(\s*(?:inr|rs\.?|₹)\s*\))?",
)  # fmt: skip
_NUMBER = re.compile(
    r"\b(?:tax\s+)?(?:invoice|bill|receipt)\s*(?:no\.?|number|num|#|id)\s*[:\-#.]*\s*"
    r"([A-Z0-9][A-Z0-9/\-_.]{1,40})",
    re.I,
)
_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]\b")
_COMPANY = re.compile(
    r"^.{0,120}\b(?:private\s+limited|pvt\.?\s*ltd\.?|limited|ltd\.?|llp|inc\.?|llc|gmbh|"
    r"enterprises?|industries|traders|solutions|technologies)\b\.?",
    re.I,
)


def _money(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _labelled(lines: list[str], label: str) -> tuple[Decimal, str] | None:
    """The amount on the last line with this label, or on the line below it."""
    for n in range(len(lines) - 1, -1, -1):
        if not (m := re.search(rf"(?<!sub)(?<!sub[\s-])\b{label}\b(.*)$", lines[n], re.I)):
            continue
        for rest in (m[1], lines[n + 1] if n + 1 < len(lines) else ""):
            amounts = re.findall(_AMOUNT, rest, re.I)
            if amounts and (value := _money(amounts[-1])):
                return value, lines[n].strip()
    return None


def bill_fields(text: str, our_name: str, our_gstin: str | None = None) -> dict[str, Any]:
    """What a vendor's bill seems to say. Whoever records it checks each field."""
    text = text[:MOST_TEXT]
    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines()]
    lines = [x for x in lines if x]
    found: dict[str, dict[str, Any]] = {}

    def keep(name: str, value: Any, words: str) -> None:
        found.setdefault(name, {"value": value, "from": words[:200]})

    us = re.sub(r"\W+", "", our_name).casefold()[:14]
    for line in lines[:40]:
        name = re.sub(
            r"^(?:from|sold\s+by|seller|supplier|vendor|for)\s*:?\s*", "", line, flags=re.I
        )
        if (m := _COMPANY.match(name)) and not (us and us in re.sub(r"\W+", "", line).casefold()):
            keep("vendor", m[0].strip(" ,:"), line)
            break
    for m in _NUMBER.finditer(" \n".join(lines)):
        # A heading such as "Invoice No. Date" is not a number.
        if any(c.isdigit() for c in m[1]):
            keep("number", m[1].rstrip(".-/"), m[0])
            break
    for name, label in (
        ("due_on", r"due\s+(?:date|on|by)|payment\s+due|pay\s+by|payable\s+by"),
        ("billed_on", r"(?:invoice|bill|receipt)\s+date|dated?\b(?!\s+of\s+supply)"),
    ):
        for n, line in enumerate(lines):
            if not (m := re.search(rf"\b(?:{label})", line, re.I)):
                continue
            if name == "billed_on" and re.search(r"\bdue\b", line[: m.start()], re.I):
                continue
            days = dates_in(line[m.end() :]) or dates_in(" ".join(lines[n + 1 : n + 2]))
            if days:
                keep(name, days[0][0], line)
                break
    for label in _TOTAL:
        if hit := _labelled(lines, label):
            keep("amount", *hit)
            break
    taxes = [hit for label in ("cgst", "sgst", "utgst", "igst") if (hit := _labelled(lines, label))]
    hit = _labelled(lines, r"total\s+(?:tax|gst)(?:\s+amount)?")
    if hit is None and taxes:
        hit = sum((t[0] for t in taxes), Decimal(0)), "; ".join(t[1] for t in taxes)
    # A tax as large as the bill was misread.
    if hit and ("amount" not in found or hit[0] < found["amount"]["value"]):
        keep("tax", *hit)
    for m in _GSTIN.finditer(text.upper()):
        if m[0] != (our_gstin or "").upper():
            keep("gstin", m[0], m[0])
            break
    if re.search(r"\b(?:usd|us\s*\$)|\$\s*\d", text, re.I):
        keep("currency", "USD", "$")
    elif re.search(r"\beur\b|€", text, re.I):
        keep("currency", "EUR", "€")
    return found


# -- promises in meeting notes -------------------------------------------------------

_MARK = re.compile(r"^\s*(?:[-*•]\s*)?(?:action(?:\s+item)?|to-?do|next\s+step|follow[\s-]?up)s?\s*[:\-]\s*"
                   r"(.+)$|^\s*[-*•]?\s*\[\s?\]\s*(.+)$", re.I)  # fmt: skip
_WILL = re.compile(r"^\s*[-*•]?\s*([A-Z][\w.'-]*(?:\s[A-Z][\w.'-]*)?|[Ww]e|I)\s+"
                   r"(?:will|shall|to|must|needs?\s+to|agreed\s+to|promised\s+to|is\s+to)\s+"
                   r"([a-z].{3,})$")  # fmt: skip
_BY = re.compile(r"\s*[,;(]?\s*\b(?:by|before|on|until)\s+", re.I)
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _when(text: str, today: date) -> date | None:
    if days := dates_in(text):
        return days[0][0]
    low = text.lower()
    if re.match(r"(?:end\s+of\s+(?:the\s+)?day|today)\b", low):
        return today
    if low.startswith("tomorrow"):
        return today + timedelta(days=1)
    if m := re.match(r"(?:(next|this)\s+)?(" + "|".join(_DAYS) + r")\b", low):
        return today + timedelta(days=(_DAYS.index(m[2]) - today.weekday() - 1) % 7 + 1)
    if re.match(r"(?:end\s+of\s+)?(?:the\s+|this\s+)?week\b", low):
        return today + timedelta(days=(4 - today.weekday()) % 7)
    if low.startswith("next week"):
        return today + timedelta(days=7)
    if m := re.match(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\b", low):
        month = _MONTHS.index(m[2][:3]) + 1
        for year in (today.year, today.year + 1):
            try:
                if (day := date(year, month, int(m[1]))) >= today:
                    return day
            except ValueError:
                return None
    return None


def promises(notes: str, today: date, people: Iterable[tuple[int, str]]) -> list[dict[str, Any]]:
    """Things somebody said they would do, as far as the notes say so plainly."""
    names: dict[str, set[int]] = {}
    for user_id, full in people:
        for name in {full.casefold(), full.split()[0].casefold()}:
            names.setdefault(name, set()).add(user_id)
    found = []
    for line in re.split(r"\n|(?<=[.;])\s+(?=[A-Z])", notes[:MOST_TEXT]):
        marked = _MARK.match(line)
        what = (marked[1] or marked[2]) if marked else line
        said = _WILL.match(what)
        if not marked and not said:
            continue
        # Two colleagues of that name: a person chooses.
        who = names.get(said[1].casefold(), set()) if said else set()
        text = said[2] if said and (who or said[1].lower() in ("we", "i")) else what
        text = text.strip(" .;-")
        due = None
        for by in _BY.finditer(text):
            if due := _when(text[by.end() :], today):
                text = text[: by.start()]
                break
        text = text[:1].upper() + text[1:]
        if len(text) >= 4:
            found.append({"what": text[:300], "owner_id": next(iter(who)) if len(who) == 1 else None,
                          "due_on": due, "from": line.strip()[:300]})  # fmt: skip
    return found[:20]


__all__ = ["ReadingError", "bill_fields", "paper_dates", "pdf_text", "promises"]
