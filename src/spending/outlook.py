"""How long the money lasts, worked out from what is recorded.

Arithmetic only. Money that has not arrived is never counted, however likely it
is, and a cost nobody recorded cannot be known.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

HORIZON = 36
ZERO = Decimal(0)
TENTH = Decimal("0.1")


def month_of(day: date) -> str:
    return f"{day:%Y-%m}"


def months_from(start: date, count: int) -> list[str]:
    first = start.year * 12 + start.month - 1
    return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(first, first + count)]


@dataclass(frozen=True)
class Cost:
    """Money that has to go out once."""

    kind: str
    label: str
    amount: Decimal
    #: When it falls due. Anything earlier than today is due now.
    on: date
    link: str = ""


@dataclass(frozen=True)
class Monthly:
    """A cost expected every month between two dates."""

    label: str
    amount: Decimal
    starts_on: date
    ends_on: date | None
    #: Months it was already billed in. Those bills are counted by themselves.
    billed: Collection[str] = ()

    def due_in(self, month: str) -> bool:
        if month < month_of(self.starts_on) or month in self.billed:
            return False
        return self.ends_on is None or month <= month_of(self.ends_on)


@dataclass
class Outlook:
    cash: Decimal
    months: list[dict[str, str]] = field(default_factory=list)
    #: None when the money outlasts the horizon.
    runs_out: str | None = None
    runway: Decimal | None = None
    #: Monthly costs since the balance was read that no bill was recorded for.
    unrecorded: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "cash": str(self.cash),
            "months": self.months,
            "runs_out": self.runs_out,
            "runway_months": None if self.runway is None else str(self.runway),
            "unrecorded": self.unrecorded,
            "horizon": HORIZON,
        }


def look_ahead(
    cash: Decimal,
    *,
    today: date,
    balance_on: date,
    once: Iterable[Cost] = (),
    monthly: Iterable[Monthly] = (),
) -> Outlook:
    """Take what is owed and expected from the cash, month by month.

    A monthly cost with no bill since the balance was read is taken as still
    owed: assuming it was paid would make the money look longer than it is.
    """
    plan = Outlook(cash=cash)
    months = months_from(today, HORIZON)
    now = months[0]
    going: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for cost in once:
        going[max(month_of(cost.on), now)][cost.kind] += cost.amount

    gap = (today.year - balance_on.year) * 12 + today.month - balance_on.month
    past = months_from(balance_on, gap)
    for cost in monthly:
        for month in past:
            if cost.due_in(month):
                going[now]["monthly"] += cost.amount
                plan.unrecorded.append(
                    {"label": cost.label, "month": month, "amount": str(cost.amount)}
                )
        for month in months:
            if cost.due_in(month):
                going[month]["monthly"] += cost.amount

    left = cash
    if left < ZERO:
        plan.runs_out, plan.runway = now, ZERO
    for index, month in enumerate(months):
        out = sum(going[month].values(), ZERO)
        opening, left = left, left - out
        plan.months.append(
            {
                "month": month,
                "bills": str(going[month]["bill"]),
                "orders": str(going[month]["order"]),
                "milestones": str(going[month]["milestone"]),
                "monthly": str(going[month]["monthly"]),
                "total": str(out),
                "left": str(left),
            }
        )
        if left < ZERO and plan.runs_out is None:
            plan.runs_out = month
            plan.runway = (index + opening / out).quantize(TENTH)
    return plan
