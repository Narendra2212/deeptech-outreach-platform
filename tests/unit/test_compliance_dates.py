"""Date arithmetic of the compliance register."""

from datetime import date

import pytest

from src.compliance.models import Category
from src.compliance.service import add_months, next_due
from src.compliance.starter import STARTER


@pytest.mark.parametrize(
    "start, months, expected",
    [
        (date(2027, 1, 31), 1, date(2027, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2027, 11, 30), 3, date(2028, 2, 29)),
        (date(2027, 12, 20), 12, date(2028, 12, 20)),
    ],
)
def test_months_end_where_the_calendar_does(start, months, expected):
    assert add_months(start, months) == expected


def test_a_month_end_does_not_drift():
    due, seen = date(2027, 1, 31), []
    for _ in range(3):
        due = next_due(date(2027, 1, 31), 1, due)
        seen.append(due)
    assert seen == [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]


def test_an_extended_deadline_does_not_shift_the_next():
    assert next_due(date(2027, 4, 11), 1, after=date(2027, 4, 20)) == date(2027, 5, 11)


def test_the_starter_list_claims_nothing():
    """It names subjects and official sites. Rules, dates and answers are for people."""
    assert len({row[0] for row in STARTER}) == len(STARTER)
    assert all(len(row) == 5 and isinstance(row[2], Category) for row in STARTER)
    sites = [site for *_, (_, site) in STARTER if site]
    assert all(s.startswith("https://") and s.endswith(".gov.in") for s in sites)
