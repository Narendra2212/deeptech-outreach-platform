"""How long the money lasts. Every figure here can be checked by hand."""

from datetime import date
from decimal import Decimal

import pytest

from src.spending.outlook import Cost, Monthly, look_ahead, months_from
from src.spending.service import SpendingError, bill_number, vendor_key

TODAY = date(2027, 1, 20)


def rent(amount=100, start=date(2026, 1, 1), end=None, billed=()):
    return Monthly("Rent", Decimal(amount), start, end, billed)


def test_months_cross_the_year():
    assert months_from(date(2026, 11, 30), 4) == ["2026-11", "2026-12", "2027-01", "2027-02"]


def test_monthly_costs_use_up_the_cash():
    plan = look_ahead(Decimal(250), today=TODAY, balance_on=TODAY, monthly=[rent()])
    # January and February are covered; March needs 100 and finds 50.
    assert plan.runs_out == "2027-03"
    assert plan.runway == Decimal("2.5")
    assert [m["left"] for m in plan.months[:3]] == ["150", "50", "-50"]


def test_a_month_already_billed_is_not_counted_again():
    bill = Cost("bill", "Rent, 1", Decimal(100), date(2027, 1, 5))
    plan = look_ahead(
        Decimal(250), today=TODAY, balance_on=TODAY, once=[bill], monthly=[rent(billed={"2027-01"})]
    )
    assert plan.months[0]["total"] == "100"
    assert plan.runs_out == "2027-03"


def test_months_nobody_recorded_since_the_balance_count_as_owed():
    plan = look_ahead(Decimal(1000), today=TODAY, balance_on=date(2026, 11, 30), monthly=[rent()])
    assert [u["month"] for u in plan.unrecorded] == ["2026-11", "2026-12"]
    assert plan.months[0]["monthly"] == "300"


def test_overdue_costs_fall_due_now_and_later_ones_in_their_month():
    once = [
        Cost("bill", "Late", Decimal(10), date(2026, 10, 1)),
        Cost("milestone", "First flight", Decimal(70), date(2027, 3, 9)),
    ]
    plan = look_ahead(Decimal(100), today=TODAY, balance_on=TODAY, once=once)
    assert plan.months[0]["bills"] == "10"
    assert plan.months[2]["milestones"] == "70"
    assert plan.months[2]["left"] == "20"
    assert plan.runs_out is None and plan.runway is None


def test_a_cost_ends_with_its_last_month():
    plan = look_ahead(
        Decimal(1000), today=TODAY, balance_on=TODAY, monthly=[rent(end=date(2027, 2, 1))]
    )
    assert plan.months[-1]["left"] == "800"


def test_money_already_gone():
    plan = look_ahead(Decimal(-5), today=TODAY, balance_on=TODAY)
    assert (plan.runs_out, plan.runway) == ("2027-01", Decimal(0))


def test_the_same_vendor_however_typed():
    assert vendor_key("ABC Motors Pvt. Ltd.") == vendor_key(" abc motors  pvt ltd")
    assert bill_number(" inv/ 12 ") == "INV/ 12"
    with pytest.raises(SpendingError):
        vendor_key(" . ")
