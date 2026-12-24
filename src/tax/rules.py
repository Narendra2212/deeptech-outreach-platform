"""Arithmetic and format checks for GST and TDS. Pure, and free of rates.

What is checked here follows from the documents themselves: a number's check
digit, amounts that must add up, and which kind of GST a place of supply
brings. Whether a tax applies is for the accountant.
"""

from __future__ import annotations

import json
import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

ZERO = Decimal(0)
CENT = Decimal("0.01")
#: Vendors round each line their own way.
ROUNDING = Decimal("1.00")
ABROAD = "96"
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman and Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other territory", ABROAD: "Outside India",
}  # fmt: skip


class TaxError(ValueError):
    """A rule of the tax papers said no."""


def gstin(value: str) -> str:
    """The number, or why it is wrong. The last character checks the others."""
    text = re.sub(r"\s", "", value).upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}", text):
        raise TaxError(f"{text} is not a GSTIN. It has 15 characters, such as 27AAPFU0939F1ZV.")
    if text[:2] not in STATES and text[:2] != "99":
        raise TaxError(f"{text[:2]} is not a state code")
    if _check_character(text[:14]) != text[14]:
        raise TaxError(f"{text} has a typing mistake: its last character does not fit the others")
    return text


def _check_character(text: str) -> str:
    total = 0
    for place, character in enumerate(text):
        product = _CHARS.index(character) * (1 + place % 2)
        total += product // 36 + product % 36
    return _CHARS[-total % 36]


def tan(value: str) -> str:
    text = re.sub(r"\s", "", value).upper()
    if not re.fullmatch(r"[A-Z]{4}\d{5}[A-Z]", text):
        raise TaxError(f"{text} is not a TAN. It has four letters, five digits and a letter.")
    return text


def state(value: str) -> str:
    if value not in STATES:
        raise TaxError(f"{value} is not a state code")
    return value


def period(value: str) -> str:
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", value):
        raise TaxError("Write the month as 2027-04")
    return value


def period_of(on: date) -> str:
    return f"{on:%Y-%m}"


def bounds(value: str) -> tuple[date, date]:
    year, month = int(value[:4]), int(value[5:])
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def before(on: date) -> str:
    """The month before a day's own."""
    return f"{on.year - (on.month == 1)}-{(on.month - 2) % 12 + 1:02}"


def year_start(on: date) -> date:
    """1 April of the financial year."""
    return date(on.year if on.month >= 4 else on.year - 1, 4, 1)


def quarter(on: date) -> tuple[date, date]:
    """The quarter of the financial year a day falls in."""
    first = (on.month - 1) // 3 * 3 + 1
    return date(on.year, first, 1), date(on.year, first + 2, monthrange(on.year, first + 2)[1])


def number_key(value: str) -> str:
    """A document number without signs and leading zeros, as people type it differently."""
    return re.sub(r"(?<![0-9])0+(?=\d)", "", re.sub(r"[^A-Z0-9]", "", value.upper())) or "0"


def percent_of(amount: Decimal, percent: Decimal) -> Decimal:
    return (amount * percent / 100).quantize(CENT, ROUND_HALF_UP)


def split(gst: Decimal, home: str, place: str) -> dict[str, Decimal]:
    """GST of one supply as CGST and SGST, or as IGST between states.

    ``home`` is the state of the one who supplies.
    """
    if home != place:
        return {"cgst": ZERO, "sgst": ZERO, "igst": gst}
    half = (gst / 2).quantize(CENT, ROUND_HALF_UP)
    return {"cgst": half, "sgst": gst - half, "igst": ZERO}


def check_gst(home: str | None, place: str | None, cgst: Decimal, sgst: Decimal, igst: Decimal):
    """Refuse amounts that contradict each other or the place of supply."""
    if igst and (cgst or sgst):
        raise TaxError("A supply has either IGST, or CGST and SGST. Not all three.")
    if abs(cgst - sgst) > ROUNDING:
        raise TaxError("CGST and SGST are equal amounts")
    if home and place and (cgst or sgst or igst):
        if home == place and igst:
            raise TaxError("Within one state GST is CGST and SGST, not IGST")
        if home != place and cgst:
            raise TaxError("Between states GST is IGST, not CGST and SGST")


# -- the portal's statement -----------------------------------------------------------


@dataclass
class Document:
    """One document from GSTR-2B."""

    kind: str
    gstin: str
    vendor: str
    number: str
    dated: date
    value: Decimal
    place: str | None
    reverse_charge: bool
    credit_available: bool
    taxable: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    igst: Decimal = ZERO
    cess: Decimal = ZERO


@dataclass
class Statement:
    gstin: str
    period: str
    documents: list[Document] = field(default_factory=list)
    #: Parts that were in the file and are not read here.
    not_read: list[str] = field(default_factory=list)


_TAX = {"taxable": ("txval",), "igst": ("igst", "iamt"), "cgst": ("cgst", "camt"),
        "sgst": ("sgst", "samt"), "cess": ("cess", "csamt")}  # fmt: skip


def read_statement(content: bytes) -> Statement:
    """Read the GSTR-2B JSON file as the portal gives it.

    The portal publishes no formal description of the file. So whatever is not
    recognised stops the reading; nothing is skipped in silence.
    """
    try:
        body = json.loads(content, parse_float=Decimal, parse_int=Decimal)
    except (ValueError, RecursionError) as exc:
        raise TaxError("This is not a JSON file. Download the GSTR-2B as JSON.") from exc
    body = body.get("data", body) if isinstance(body, dict) else None
    if not isinstance(body, dict) or "rtnprd" not in body or "gstin" not in body:
        raise TaxError("This is not a GSTR-2B file: it has no GSTIN and return period")
    month = re.fullmatch(r"(0[1-9]|1[0-2])(20\d\d)", str(body["rtnprd"]).zfill(6))
    if not month:
        raise TaxError("The return period in the file cannot be read")
    sections = body.get("docdata") or {}
    if not isinstance(sections, dict):
        raise TaxError("The file has a layout that is not known here")
    found = Statement(gstin(str(body["gstin"])), f"{month[2]}-{month[1]}")
    for name, rows in sections.items():
        if name == "b2b":
            found.documents += _documents(rows, "inv", "invoice", "inum")
        elif name == "cdnr":
            found.documents += _documents(rows, "nt", "note", "ntnum")
        elif rows:
            found.not_read.append(name)
    keys = [(d.kind, d.gstin, number_key(d.number)) for d in found.documents]
    if len(keys) != len(set(keys)):
        raise TaxError("The file has the same document twice")
    return found


def _documents(rows: Any, inner: str, kind: str, number: str) -> list[Document]:
    found = []
    try:
        for row in rows:
            for entry in row[inner]:
                word = kind
                if kind == "note":
                    word = {"C": "credit_note", "D": "debit_note"}[str(entry["typ"]).upper()[:1]]
                item = Document(
                    kind=word,
                    gstin=gstin(str(row["ctin"])),
                    vendor=str(row.get("trdnm") or row["ctin"])[:300],
                    number=str(entry[number]).strip()[:100],
                    dated=datetime.strptime(str(entry["dt"]), "%d-%m-%Y").date(),
                    value=_amount(entry["val"]),
                    place=str(entry["pos"]).zfill(2) if entry.get("pos") else None,
                    reverse_charge=str(entry.get("rev", "N")).upper() == "Y",
                    credit_available=str(entry["itcavl"]).upper() == "Y",
                )
                # Amounts stand on the document, or on its lines by rate.
                parts = [entry] if "txval" in entry else entry["items"]
                for part in parts:
                    for name, keys in _TAX.items():
                        value = next((part[k] for k in keys if k in part), 0)
                        setattr(item, name, getattr(item, name) + _amount(value))
                if not item.number:
                    raise TaxError("A document in the file has no number")
                found.append(item)
    except TaxError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise TaxError(
            "The file has a layout that is not known here, so nothing was read from it"
        ) from exc
    return found


def _amount(value: Any) -> Decimal:
    try:
        found = Decimal(str(value or 0)).quantize(CENT)
    except InvalidOperation as exc:
        raise TaxError("An amount in the file cannot be read") from exc
    if not found.is_finite():
        raise TaxError("An amount in the file cannot be read")
    return found
