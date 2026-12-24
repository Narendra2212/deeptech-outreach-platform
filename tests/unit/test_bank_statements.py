"""Reading statements and deciding what a line belongs to."""

import io
from datetime import date
from decimal import Decimal

import httpx
import pytest

from src.banking.feeds import FeedError, RazorpayX
from src.banking.matching import Record, Seen, pair
from src.banking.statements import Line, StatementError, fingerprints, parse, problem

D = Decimal

HDFC = b"""Statement of account,,,,,,
Account No,XXXXXXXX1234,,,,,
,,,,,,
Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
01/12/26,NEFT DR-ABC MOTORS,N123456789,01/12/26,"60,000.00",,"4,40,000.00"
03/12/26,"UPI-CLOUD, SERVER",0000000000,03/12/26,1500.50,,"4,38,499.50"
05/12/26,IMPS CR-ACME STEEL,IMPS99887,05/12/26,,"1,00,000.00","5,38,499.50"
,,,,,,
Opening Balance,Dr Count,,,,,
"""


def test_a_bank_file_with_a_preamble():
    lines = parse("hdfc.csv", HDFC)
    assert [(str(x.on), x.amount) for x in lines] == [
        ("2026-12-01", D("-60000.00")),
        ("2026-12-03", D("-1500.50")),
        ("2026-12-05", D("100000.00")),
    ]
    assert lines[0].reference == "N123456789" and lines[1].reference is None
    assert lines[2].balance == D("538499.50") and problem(lines) is None
    assert "missing" in problem(lines, D("400000.00"))
    assert problem(lines, D("500000.00")) is None


def test_newest_first_with_one_amount_column():
    text = (
        b"Txn Date;Description;Amount;Dr/Cr;Balance\n"
        b"05-Dec-2026;Fee;10.00;DR;990.00\n05-Dec-2026;In;500;CR;1000.00\n"
        b"04-Dec-2026;Out;100;DR;500.00\n"
    )
    lines = parse("x.csv", text)
    assert [x.amount for x in lines] == [D(-100), D(500), D(-10)] and problem(lines) is None
    same_day = b"Date,Details,Debit,Credit,Balance\n1/12/2026,b,10,,90\n1/12/2026,a,,100,100\n"
    assert [x.description for x in parse("y.csv", same_day)] == ["a", "b"]


def test_an_excel_file():
    from openpyxl import Workbook

    book = Workbook()
    for row in (["Transaction Date", "Particulars", "Debit", "Credit", "Balance (INR)"],
                [date(2026, 12, 1), "Rent", 0.1, None, 99.9]):  # fmt: skip
        book.active.append(row)
    held = io.BytesIO()
    book.save(held)
    (line,) = parse("s.xlsx", held.getvalue())
    assert (line.amount, line.balance) == (D("-0.10"), D("99.90"))


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (b"", "empty"),
        (b"%PDF-1.7", "PDF"),
        (b"a,b\n1,2\n", "No heading row"),
        (b"Date,Narration,Debit,Credit\n", "no transactions"),
        (b"Date,Narration,Debit,Credit\n32/13/2026,x,5,\n", "Row 2: the date"),
        (b"Date,Narration,Debit,Credit\n01/12/2026,x,abc,\n", "Row 2"),
        (b"Date,Narration,Debit,Credit\n01/12/2026,x,5,6\n", "both a debit and a credit"),
        (b"Date,Narration,Amount,Type\n01/12/2026,x,5,CHQ\n", "does not say whether"),
        (b"Date,Narration,Debit,Credit\n01/12/2026,x,NaN,\n", "not an amount"),
        (b"<html><table>", "not a CSV"),
        (b"PK\x03\x04rubbish", "cannot be opened"),
    ],
)
def test_what_cannot_be_read_is_refused(text, why):
    with pytest.raises(StatementError, match=why):
        parse("x.csv", text)


def test_overlapping_statements_have_the_same_prints():
    a, b = Line(date(2026, 12, 1), D(-5), "Tea  shop"), Line(date(2026, 12, 1), D(-5), "TEA SHOP")
    one, two = fingerprints([a]), fingerprints([b, b])
    assert one[0] == two[0] != two[1]


def test_only_certain_pairs_are_made():
    on = date(2026, 12, 1)

    def line(n, amount, text):
        return Seen(n, on, D(amount), text)

    def record(n, amount, ref="", name="", day=on):
        return Record("bill_payment", n, D(amount), "", "", day, ref, name)

    by_ref = pair([line(1, -60, "NEFT/HDFCN5200/ABC")], [record(1, -60, "HDFC-N5200")])
    assert len(by_ref) == 1
    assert not pair([line(1, -60, "something")], [record(1, -60, "UTR", "ABC Motors")])
    assert pair([line(1, -60, "UPI ABCMOTORSPVT")], [record(1, -60, "x", "ABCMotors Pvt Ltd")])
    # The amount must agree to the paisa.
    assert not pair([line(1, "-60.01", "N5200123")], [record(1, -60, "N5200123")])
    # Two bills of one vendor and one amount: a person decides.
    two = [record(1, -60, "a", "Motors"), record(2, -60, "b", "Motors")]
    assert not pair([line(1, -60, "Motors")], two)
    # A legal form or a common word is not a name.
    assert not pair([line(1, -60, "Private Limited")], [record(1, -60, "", "Private Limited")])


def _feed(answer):
    return RazorpayX("key", "secret", "7878780080316316", transport=httpx.MockTransport(answer))


async def test_the_feed_reads_every_page():
    asked = []

    def answer(request):
        asked.append(dict(request.url.params))
        assert request.method == "GET" and request.headers["authorization"].startswith("Basic")
        skip = int(request.url.params["skip"])
        ids = range(skip, min(skip + 100, 101))
        items = [
            {"id": f"txn_{i}", "entity": "transaction", "currency": "INR", "credit": 0,
             "debit": 1050, "balance": 1050 * i, "created_at": 1796100000 - i,
             "source": {"entity": "payout", "utr": f"UTR{i}", "notes": {"for": "Motors"}}}
            for i in ids
        ]  # fmt: skip
        return httpx.Response(200, json={"entity": "collection", "items": items})

    lines = await _feed(answer).lines(date(2026, 12, 1), date(2026, 12, 2))
    assert len(asked) == 2 and len(lines) == 101
    assert lines[-1].amount == D("-10.50") and lines[-1].reference == "UTR0"
    assert "Motors" in lines[0].description and problem(lines) is None


@pytest.mark.parametrize(
    ("status", "body", "why"),
    [
        (401, {}, "refused the key"),
        (500, {}, "HTTP 500"),
        (200, {"items": "x"}, "unexpected"),
        (200, {"items": [{"id": "a", "currency": "INR", "created_at": 1, "credit": 5, "debit": 5}]}, "neither"),
        (200, {"items": [{"id": "a", "currency": "INR", "created_at": 1, "credit": 1.5, "debit": 0}]}, "whole number"),
    ],
)  # fmt: skip
async def test_a_strange_answer_records_nothing(status, body, why):
    feed = _feed(lambda _: httpx.Response(status, json=body))
    with pytest.raises(FeedError, match=why) as caught:
        await feed.lines(date(2026, 12, 1), date(2026, 12, 2))
    assert "78787" not in str(caught.value)
