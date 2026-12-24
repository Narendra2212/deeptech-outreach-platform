"""Where a plan is heading."""

from datetime import date, timedelta

import src.database  # noqa: F401 - the models need each other
from src.projects.models import Milestone, MilestoneState
from src.projects.schedule import TEMPLATES, forecast

ON = date(2027, 1, 10)


def step(id_, due, waits=(), starts=None, state=MilestoneState.PLANNED, done=None):
    return Milestone(id=id_, title=f"M{id_}", due_on=ON + timedelta(days=due), state=state,
                     starts_on=starts is not None and ON + timedelta(days=starts) or None,
                     completed_on=done, waits_for=list(waits))  # fmt: skip


def moves(plan):
    return {m["id"]: (m["to"] - ON).days for m in forecast(plan, ON)["moves"]}


def test_a_plan_on_time_does_not_move():
    a = step(1, 5)
    assert moves([a, step(2, 10, [a])]) == {}


def test_a_delay_moves_what_waits_for_it():
    a = step(1, -4)
    b = step(2, 6, [a])
    found = forecast([a, b, step(3, 8)], ON)
    assert moves([a, b, step(3, 8)]) == {1: 0, 2: 10}
    assert [d["id"] for d in found["deciding"]] == [1, 2]
    assert found["ready_on"] == ON + timedelta(days=10)
    assert found["moves"][1]["because"] == "M1"


def test_free_time_before_the_start_takes_up_a_delay():
    a = step(1, -4)
    assert moves([a, step(2, 20, [a], starts=10)]) == {1: 0}


def test_what_is_finished_or_cancelled_holds_nothing_up():
    done = step(1, -9, state=MilestoneState.COMPLETED, done=ON - timedelta(days=2))
    gone = step(2, -9, state=MilestoneState.CANCELLED)
    assert moves([done, gone, step(3, 1, [done, gone])]) == {}
    assert forecast([], ON)["ready_on"] is None


def test_ready_plans_hold_together():
    for _, steps in TEMPLATES.values():
        for n, s in enumerate(steps):
            assert all(w < n and steps[w].day <= s.day for w in s.after), s.title
