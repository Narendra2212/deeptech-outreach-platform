"""Number checks, arithmetic and the portal's file."""

import json
from datetime import date
from decimal import Decimal

import pytest

from src.tax.rules import (
    TaxError,
    before,
    check_gst,
    gstin,
    number_key,
    quarter,
    read_statement,
    split,
    tan,
    year_start,
)

D = Decimal
OURS, THEIRS = "27AAPFU0939F1ZV", "29AAGCB7383J1Z4"


def test_a_gstin_checks_itself():
    assert gstin(" 27aapfu0939f1zv ") == OURS and gstin(THEIRS) == THEIRS
    for wrong in ("27AAPFU0939F1ZW", "28AAPFU0939F1ZV", "27AAPFU0939F1Z", "00AAPFU0939F1ZV"):
        with pytest.raises(TaxError):
            gstin(wrong)
    assert tan("mumA12345b") == "MUMA12345B"


def test_dates_follow_the_financial_year():
    assert before(date(2027, 1, 5)) == "2026-12" and before(date(2027, 3, 1)) == "2027-02"
    assert year_start(date(2027, 3, 31)) == date(2026, 4, 1)
    assert quarter(date(2027, 2, 9)) == (date(2027, 1, 1), date(2027, 3, 31))


def test_numbers_people_type_differently():
    assert number_key("INV/0012") == number_key("inv 12") == number_key("INV-012")
    assert number_key("INV-120") != number_key("INV-12")


def test_which_gst_a_place_brings():
    assert split(D("18.01"), "27", "27") == {"cgst": D("9.01"), "sgst": D("9.00"), "igst": D(0)}
    assert split(D(18), "29", "27")["igst"] == 18
    check_gst("27", "27", D(9), D(9), D(0))
    for home, place, *amounts in (
        ("27", "27", D(0), D(0), D(18)), ("29", "27", D(9), D(9), D(0)),
        (None, None, D(9), D(5), D(0)), ("27", "27", D(9), D(9), D(1)),
    ):  # fmt: skip
        with pytest.raises(TaxError):
            check_gst(home, place, *amounts)


def portal(*invoices, notes=(), own=OURS, period="122026", **sections):
    row = [{"ctin": THEIRS, "trdnm": "ABC Motors", "inv": list(invoices)}] if invoices else []
    if notes:
        sections["cdnr"] = [{"ctin": THEIRS, "trdnm": "ABC Motors", "nt": list(notes)}]
    body = {"gstin": own, "rtnprd": period, "docdata": {"b2b": row} | sections}
    return json.dumps({"data": body}).encode()


def invoice(number="B-1", value=11800, igst=1800, on="05-12-2026", **values):
    return {"inum": number, "dt": on, "val": value, "pos": "27", "rev": "N", "itcavl": "Y",
            "items": [{"rt": 18, "txval": value - igst, "igst": igst}]} | values  # fmt: skip


def test_the_portal_file():
    note = {"ntnum": "C1", "typ": "C", "dt": "09-12-2026", "val": 118, "itcavl": "N",
            "txval": 100, "igst": 18.0}  # fmt: skip
    found = read_statement(portal(invoice(), notes=[note], isd=[{"x": 1}]))
    assert (found.gstin, found.period, found.not_read) == (OURS, "2026-12", ["isd"])
    first, second = found.documents
    assert (first.taxable, first.igst, first.place) == (D(10000), D(1800), "27")
    assert second.kind == "credit_note" and not second.credit_available


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (b"hello", "not a JSON"),
        (b"[]", "not a GSTR-2B"),
        (json.dumps({"gstin": OURS, "rtnprd": "132026"}).encode(), "period"),
        (portal(invoice(), invoice()), "twice"),
        (portal({"inum": "B-1", "dt": "05-12-2026"}), "layout"),
        (portal(invoice(dt="2026-12-05")), "layout"),
        (portal(invoice(val="abc")), "amount"),
    ],
)
def test_an_unknown_file_is_refused(content, why):
    with pytest.raises(TaxError, match=why):
        read_statement(content)
