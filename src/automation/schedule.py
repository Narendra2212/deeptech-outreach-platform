"""When a job is due. Times are the company's own, not UTC."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from celery.schedules import ParseException, crontab

from src.automation.errors import AutomationError

DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


def parse(line: str) -> crontab:
    fields = line.split()
    if len(fields) != 5:
        raise AutomationError("A schedule has five parts: minute, hour, day, month and weekday")
    minute, hour, day, month, weekday = fields
    try:
        cron = crontab(
            minute=minute, hour=hour, day_of_month=day, month_of_year=month, day_of_week=weekday
        )
    except (ParseException, ValueError) as exc:
        raise AutomationError(f"That schedule cannot be read: {exc}") from exc
    if len(cron.minute) > 12:
        raise AutomationError("A job may run at most every five minutes")
    return cron


def _times(line: str, after: datetime, zone: ZoneInfo) -> Iterator[datetime]:
    """Each due time after a moment, in order, as naive UTC."""
    cron = parse(line)
    start = after.replace(tzinfo=UTC).astimezone(zone)
    for offset in range(400):
        day = start.date() + timedelta(days=offset)
        if (
            day.month not in cron.month_of_year
            or day.day not in cron.day_of_month
            or day.isoweekday() % 7 not in cron.day_of_week
        ):
            continue
        for hour in sorted(cron.hour):
            for minute in sorted(cron.minute):
                at = datetime.combine(day, time(hour, minute), zone).astimezone(UTC)
                if (moment := at.replace(tzinfo=None)) > after:
                    yield moment


def next_time(line: str, after: datetime, zone: ZoneInfo) -> datetime | None:
    return next(_times(line, after, zone), None)


def in_words(line: str) -> str:
    """The schedules offered on screen, in plain words. Anything else as written."""
    minute, hour, day, month, weekday = line.split()
    if (day, month) == ("*", "*"):
        if minute.startswith("*/") and (hour, weekday) == ("*", "*"):
            return f"Every {minute[2:]} minutes"
        if minute.isdigit() and (hour, weekday) == ("*", "*"):
            return f"Every hour, {minute} minutes past"
        if minute.isdigit() and hour.isdigit():
            at = f"at {int(hour):02}:{int(minute):02}"
            if weekday == "*":
                return f"Every day {at}"
            if weekday.isdigit() and int(weekday) < 7:
                return f"Every {DAYS[int(weekday)]} {at}"
    return line
