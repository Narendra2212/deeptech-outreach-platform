"""Reading a bank statement, whatever the bank calls its columns.

Pure: bytes in, lines out. Nothing is guessed. A file that cannot be read with
certainty is refused, and says why.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

MOST_LINES = 20_000
CENT = Decimal("0.01")


class StatementError(ValueError):
    """The file cannot be read with certainty."""


@dataclass(frozen=True)
class Line:
    on: date
    amount: Decimal
    description: str
    reference: str | None = None
    balance: Decimal | None = None
    #: The bank's own id for it, when its service gives one.
    key: str | None = None


#: What banks call each column. Compared without case, spaces or signs.
_NAMES = {
    "on": ("date", "txndate", "transactiondate", "trandate", "postdate", "postingdate"),
    "description": (
        "narration", "description", "particulars", "transactiondetails", "details", "remarks",
        "transactionremarks", "transactiondescription", "transactionparticulars",
    ),
    "reference": (
        "refno", "reference", "chqrefnumber", "chequeno", "chqno", "refnochequeno", "utr",
        "chqrefno", "referencenumber", "refchequeno", "transactionid", "utrnumber", "chequenumber",
        "tranid", "referenceno",
    ),
    "out": (
        "withdrawal", "withdrawalamt", "withdrawalamount", "debit", "debitamount", "withdrawals",
        "dr", "debitamt", "withdrawaldr", "paidout",
    ),
    "in": (
        "deposit", "depositamt", "depositamount", "credit", "creditamount", "deposits", "cr",
        "creditamt", "depositcr", "paidin",
    ),
    "amount": ("amount", "transactionamount", "amt"),
    "sign": ("drcr", "crdr", "type", "transactiontype", "debitcredit"),
    "balance": ("balance", "closingbalance", "runningbalance", "availablebalance", "balanceamount"),
}  # fmt: skip
_DATES = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d-%b-%y",
          "%d %b %Y", "%d %b %y", "%d %B %Y", "%d/%b/%Y", "%Y-%m-%d")  # fmt: skip


def _plain(text: Any) -> str:
    # "Balance (INR)" is a balance, and "particulars" does not end in rupees.
    text = re.sub(r"[\W_](inr|rs|usd|eur|gbp)\W*$", "", str(text or "").strip().lower())
    return re.sub(r"[^a-z]", "", text)


def read_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = re.sub(r"\s+", " ", str(value or "").strip())
    # A time after the date says nothing about the day.
    text = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?( ?[AaPp][Mm])?$", "", text)
    for form in _DATES:
        try:
            found = datetime.strptime(text, form).date()
        except ValueError:
            continue
        # "%Y" also reads "26" as the year 26.
        return found if found.year > 1900 else None
    return None


def read_amount(value: Any) -> Decimal | None:
    """An exact amount, or None when the cell holds none. "1,00,000.00 Dr" is negative."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        # A spreadsheet stores 0.1 as a fraction; its two decimals are what was typed.
        return Decimal(repr(value)).quantize(CENT)
    text = str(value).strip()
    if text in ("", "-", "--"):
        return None
    sign = 1
    if match := re.search(r"\(?\s*(dr|cr)\.?\s*\)?$", text, re.I):
        sign = -1 if match[1].lower() == "dr" else 1
        text = text[: match.start()].strip()
    if text.startswith("(") and text.endswith(")"):
        text, sign = text[1:-1], -sign
    text = re.sub(r"^(inr|rs\.?|₹)\s*", "", text, flags=re.I).replace(",", "").replace(" ", "")
    try:
        found = Decimal(text)
    except InvalidOperation as exc:
        raise StatementError(f"“{str(value)[:40]}” is not an amount") from exc
    if not found.is_finite() or found != found.quantize(CENT):
        raise StatementError(f"“{str(value)[:40]}” is not an amount")
    return sign * found.quantize(CENT)


def _rows(filename: str, content: bytes) -> list[list[Any]]:
    if content[:4] == b"PK\x03\x04":
        return _sheet(content)
    if content[:4] == b"\xd0\xcf\x11\xe0":
        raise StatementError("This is an old Excel file. Save it as .xlsx or CSV and try again.")
    if content[:5] == b"%PDF-":
        raise StatementError("A PDF cannot be read with certainty. Download it as CSV or Excel.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise StatementError("The file is not readable text")
    if "\x00" in text or re.search(r"<(html|table)\b", text[:2000], re.I):
        raise StatementError("This is not a CSV file. Open it in Excel and save it as CSV.")
    sample = text[:8000]
    delimiter = max(",;\t|", key=sample.count)
    try:
        return list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise StatementError("The CSV file is damaged") from exc


def _sheet(content: bytes) -> list[list[Any]]:
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            # A small file can unpack to gigabytes.
            if sum(entry.file_size for entry in archive.infolist()) > 200_000_000:
                raise StatementError("The file is too large")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheet = book.worksheets[0]
        rows = []
        for row in sheet.iter_rows(values_only=True, max_col=40):
            rows.append(list(row))
            if len(rows) > MOST_LINES + 200:
                break
        return rows
    except StatementError:
        raise
    except Exception as exc:
        raise StatementError("The Excel file cannot be opened") from exc


def _columns(row: Sequence[Any]) -> dict[str, int] | None:
    found: dict[str, int] = {}
    keys = [_plain(cell) for cell in row]
    for name, known in _NAMES.items():
        # The first name in the list that the bank uses.
        for word in known:
            if word in keys:
                found[name] = keys.index(word)
                break
    has_money = "amount" in found or ("in" in found and "out" in found)
    return found if "on" in found and "description" in found and has_money else None


def parse(filename: str, content: bytes) -> list[Line]:
    """The lines of a statement, oldest first."""
    if not content:
        raise StatementError("The file is empty")
    rows = _rows(filename, content)
    found = ((n, c) for n, row in enumerate(rows[:100]) if (c := _columns(row)))
    start, columns = next(found, (0, None))
    if columns is None:
        raise StatementError(
            "No heading row was found. It needs a date, a description, and either debit and "
            "credit or an amount."
        )
    if "amount" in columns and not ("in" in columns and "out" in columns):
        columns.pop("in", None)
        columns.pop("out", None)
    else:
        columns.pop("amount", None)

    lines = []
    for number, row in enumerate(rows[start + 1 :], start + 2):

        def cell(name: str, row: list[Any] = row) -> Any:
            place = columns.get(name)
            return row[place] if place is not None and place < len(row) else None

        day = read_day(cell("on"))
        if day is None:
            # Totals, notes and empty rows have no date. A row with a date that
            # cannot be read must not vanish.
            if re.search(r"\d{1,4}[/\-. ]\w{1,9}[/\-. ]\d{2,4}", str(cell("on") or "")):
                raise StatementError(f"Row {number}: the date “{cell('on')}” is not clear")
            continue
        try:
            amount = _signed(cell)
            balance = read_amount(cell("balance"))
        except StatementError as exc:
            raise StatementError(f"Row {number}: {exc}") from exc
        if not amount:
            continue
        text = re.sub(r"\s+", " ", str(cell("description") or "")).strip()
        reference = re.sub(r"\s+", " ", str(cell("reference") or "")).strip()
        # Banks print an empty reference as zeros.
        reference = "" if set(reference) <= {"0", "-", "."} else reference
        lines.append(Line(day, amount, text[:2000] or "-", reference[:300] or None, balance))
        if len(lines) > MOST_LINES:
            raise StatementError(f"More than {MOST_LINES:,} lines. Import a shorter period.")
    if not lines:
        raise StatementError("There are no transactions in it")
    return in_order(lines)


def _signed(cell: Any) -> Decimal | None:
    """The amount with its direction. A line without a clear direction is refused."""
    gone, came = read_amount(cell("out")), read_amount(cell("in"))
    if gone or came:
        if gone and came:
            raise StatementError("both a debit and a credit")
        return abs(came) if came else -abs(gone)
    raw = cell("amount")
    amount = read_amount(raw)
    if not amount:
        return None
    if kind := str(cell("sign") or "").strip().lower():
        if kind.startswith(("d", "withdraw")):
            return -abs(amount)
        if kind.startswith(("c", "deposit")) and not kind.startswith("ch"):
            return abs(amount)
        raise StatementError(f"“{kind}” does not say whether money came in or went out")
    # With one plain column, minus means out.
    return amount


def _breaks(lines: Sequence[Line]) -> int:
    """How often the running balance does not follow from the line before."""
    return sum(
        1
        for before, line in zip(lines, lines[1:], strict=False)
        if None not in (before.balance, line.balance)
        and before.balance + line.amount != line.balance
    )


def in_order(lines: list[Line]) -> list[Line]:
    """Oldest first. Some banks print the newest first; the balance tells which."""
    backwards = lines[::-1]
    if lines[0].on != lines[-1].on:
        return lines if lines[0].on < lines[-1].on else backwards
    return backwards if _breaks(backwards) < _breaks(lines) else lines


def problem(lines: Sequence[Line], before: Decimal | None = None) -> str | None:
    """Why the statement does not add up, if it does not."""
    if any(line.balance is None for line in lines):
        return None
    if before is not None and before + lines[0].amount != lines[0].balance:
        gap = lines[0].balance - lines[0].amount - before
        return (
            f"The statement starts {gap:,.2f} away from where the last one ended. "
            "Lines in between are missing."
        )
    count = _breaks(lines)
    if not count:
        return None
    return f"The running balance does not add up in {count} place{'s' if count > 1 else ''}."


def fingerprints(lines: Iterable[Line]) -> list[str]:
    """The same line in two statements gets the same one; two equal lines on a day do not."""
    seen: Counter[tuple] = Counter()
    found = []
    for line in lines:
        if line.key:
            found.append(hashlib.sha256(f"id:{line.key}".encode()).hexdigest())
            continue
        # Spelled out, because banks add spaces and change case between formats.
        text = re.sub(r"\W+", "", line.description).lower()
        key = (str(line.on), str(line.amount), text, str(line.balance or ""))
        seen[key] += 1
        found.append(hashlib.sha256(repr((key, seen[key])).encode()).hexdigest())
    return found
