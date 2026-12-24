"""What is read out of text: right where it is plain, and nothing where it is not."""

from datetime import date
from decimal import Decimal

import pytest

from src.utils.reading import ReadingError, bill_fields, paper_dates, pdf_text, promises

BILL = """
TAX INVOICE
Sold by: ABC Motors Pvt. Ltd.
GSTIN: 29ABCDE1234F1Z5
Bill to: Aerora Dynamics Private Limited
GSTIN: 27AAAAA0000A1Z5
Invoice No: AM/2026-27/0481
Invoice Date: 05/12/2026   Due Date: 04-Jan-2027
Motor 5010 360KV   4   7,500.00   30,000.00
Sub Total 30,000.00
CGST 9% 2,700.00
SGST 9% 2,700.00
Grand Total ₹ 35,400.00
"""


def read(text, **ours):
    return {k: v["value"] for k, v in bill_fields(text, "Aerora Dynamics", **ours).items()}


def test_a_plain_bill_is_read():
    assert read(BILL, our_gstin="27AAAAA0000A1Z5") == {
        "vendor": "ABC Motors Pvt. Ltd.",
        "number": "AM/2026-27/0481",
        "billed_on": date(2026, 12, 5),
        "due_on": date(2027, 1, 4),
        "amount": Decimal("35400.00"),
        "tax": Decimal("5400.00"),
        "gstin": "29ABCDE1234F1Z5",
    }


def test_our_own_name_is_never_the_vendor():
    assert "vendor" not in read("Aerora Dynamics Private Limited\nTotal 500.00")


def test_a_heading_is_not_a_number_and_a_subtotal_is_not_the_total():
    found = read("Invoice No. Date\nSub Total 100.00\nCGST 9.00")
    assert "number" not in found and "amount" not in found


def test_a_tax_as_large_as_the_bill_is_left_out():
    assert "tax" not in read("Total 100.00\nIGST 100.00")


@pytest.mark.parametrize("text", ["", "Dear all, thank you.", "31/02/2026 Total abc"])
def test_nothing_is_made_up(text):
    assert read(text) == {}


def test_the_dates_of_an_agreement():
    text = (
        "This Agreement is made on 1st April 2026 between the parties. It is effective from "
        "15 April 2026 and shall remain in force until 14 April 2027. It will automatically renew "
        "for a further year."
    )
    found = {k: v["value"] for k, v in paper_dates(text).items()}
    assert found == {
        "signed_on": date(2026, 4, 1),
        "starts_on": date(2026, 4, 15),
        "expires_on": date(2027, 4, 14),
        "renews_itself": True,
    }
    assert "15 April 2026" in paper_dates(text)["starts_on"]["from"]


def test_a_date_with_no_meaning_is_not_given_one():
    assert paper_dates("Call me. 12/03/2026. Thanks.") == {}


PEOPLE = [(1, "Asha Rao"), (2, "Ravi Kumar"), (3, "Ravi Shah")]
MONDAY = date(2026, 12, 21)


def test_promises_are_read_from_notes():
    notes = """They liked the demo.
Asha will send the test report by Friday.
Action: book the site visit before 5 January
Ravi to share drawings by 02/01/2027
- We will check the budget.
The customer will decide next quarter."""
    found = promises(notes, MONDAY, PEOPLE)
    assert [(p["what"], p["owner_id"], p["due_on"]) for p in found] == [
        ("Send the test report", 1, date(2026, 12, 25)),
        ("Book the site visit", None, date(2027, 1, 5)),
        # Two people called Ravi: somebody chooses.
        ("Share drawings", None, date(2027, 1, 2)),
        ("Check the budget", None, None),
    ]


def test_a_file_that_is_no_pdf_is_refused():
    with pytest.raises(ReadingError, match="not a PDF"):
        pdf_text(b"<html>")
