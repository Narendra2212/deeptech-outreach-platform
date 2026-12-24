"""The days a repeating task falls on, and codes for the second sign-in step."""

from datetime import date

import pytest

from src.core.security import (
    STEP,
    check_password,
    new_recovery_codes,
    recovery_hash,
    totp,
    totp_step,
)
from src.tasks.models import Every, RepeatingTask
from src.tasks.service import next_day


@pytest.mark.parametrize(
    ("every", "first", "after", "expected"),
    [
        ("day", "2027-01-01", "2027-01-31", "2027-02-01"),
        ("workday", "2027-01-01", "2027-01-01", "2027-01-04"),
        ("week", "2027-01-05", "2027-01-05", "2027-01-12"),
        ("week", "2027-01-05", "2027-01-10", "2027-01-12"),
        # The last day of a short month, then the 31st again.
        ("month", "2027-01-31", "2027-01-31", "2027-02-28"),
        ("month", "2027-01-31", "2027-02-28", "2027-03-31"),
        ("quarter", "2027-01-15", "2027-01-15", "2027-04-15"),
        ("year", "2028-02-29", "2028-02-29", "2029-02-28"),
        ("month", "2027-05-01", "2027-01-01", "2027-05-01"),
    ],
)
def test_next_day(every, first, after, expected):
    item = RepeatingTask(every=Every(every), first_on=date.fromisoformat(first))
    assert next_day(item, date.fromisoformat(after)) == date.fromisoformat(expected)


def test_codes_follow_the_published_examples_and_work_once():
    # RFC 6238, appendix B, shortened to six digits.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp(secret, 59 // STEP) == "287082"
    assert totp(secret, 1111111109 // STEP) == "081804"
    assert totp_step(secret, "287082", None, now=59) == 1
    assert totp_step(secret, "287082", None, now=85) == 1
    assert totp_step(secret, "287082", 1, now=59) is None
    assert totp_step(secret, "287082", None, now=300) is None


def test_recovery_codes_are_read_however_they_are_typed():
    codes = new_recovery_codes()
    assert len(set(codes)) == 10
    assert recovery_hash(codes[0].upper().replace("-", " ")) == recovery_hash(codes[0])


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaaaa", "personexample12"])
def test_weak_passwords_are_refused(password):
    with pytest.raises(ValueError):
        check_password(password, "person@example.com")
