"""Where a plan is heading, worked out from its own dates, and ready-made plans.

Arithmetic only. A forecast changes nothing: a person looks at it and takes the
new dates over, or leaves the plan as it is.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from src.projects.models import Milestone, MilestoneState


def forecast(milestones: Iterable[Milestone], on: date) -> dict[str, Any]:
    """The earliest dates the plan still allows.

    Something late can finish today at best. What waits for it keeps its own
    duration, or where no start is given, moves by as many days as what it
    waits for.
    """
    plan = {m.id: m for m in milestones if m.state != MilestoneState.CANCELLED}
    ends: dict[int, date] = {}
    held_by: dict[int, int | None] = {}

    def end_of(m: Milestone) -> date:
        if m.id in ends:
            return ends[m.id]
        if m.state == MilestoneState.COMPLETED:
            held_by[m.id], ends[m.id] = None, m.completed_on or m.due_on
            return ends[m.id]
        best, why = max(m.due_on, on), None
        for before in m.waits_for:
            if before.id not in plan:
                continue
            ready = end_of(plan[before.id])
            took = m.due_on - (m.starts_on or before.due_on)
            earliest = ready + max(took, timedelta(0))
            if before.state != MilestoneState.COMPLETED and earliest >= best:
                best, why = earliest, before.id
        ends[m.id], held_by[m.id] = best, why
        return best

    for m in plan.values():
        end_of(m)
    waiting = [m for m in plan.values() if m.state != MilestoneState.COMPLETED]
    last = max(waiting, key=lambda m: (ends[m.id], m.id), default=None)
    chain, at = [], last.id if last else None
    while at:
        chain.insert(0, at)
        at = held_by[at]
    return {
        "ready_on": ends[last.id] if last else None,
        "planned_on": max((m.due_on for m in waiting), default=None),
        #: What decides the last date. A day lost here is a day lost at the end.
        "deciding": [{"id": i, "title": plan[i].title} for i in chain],
        "moves": [
            {"id": m.id, "title": m.title, "from": m.due_on, "to": ends[m.id],
             "because": plan[held_by[m.id]].title if held_by[m.id] else None}
            for m in sorted(waiting, key=lambda m: (ends[m.id], m.id))
            if ends[m.id] != m.due_on
        ],
    }  # fmt: skip


@dataclass(frozen=True)
class Step:
    title: str
    done_when: str
    #: Days after the plan begins.
    day: int
    #: Positions, in this list, of what it waits for.
    after: tuple[int, ...] = ()


#: Starting points to change. The days are only an even spread, not a promise.
TEMPLATES: dict[str, tuple[str, tuple[Step, ...]]] = {
    "prototype": ("Build and show a prototype", (
        Step("Goals and limits agreed", "The founders signed off what this prototype must show", 7),
        Step("Budget approved", "The budget of this project is active", 14, (0,)),
        Step("Design ready to build", "The design review was held and its open points are closed",
             35, (0,)),
        Step("Parts ordered", "Every order on the parts list is placed", 42, (1, 2)),
        Step("Parts received and checked", "Every part is in and matches its order", 70, (3,)),
        Step("Prototype assembled", "It is complete and photographed", 91, (4,)),
        Step("Safety check before first use", "The checklist is signed by the person responsible",
             98, (5,)),
        Step("Tests done and written up", "The report shows each goal as met or not met",
             126, (6,)),
        Step("Demonstration held", "It was shown, and the feedback is recorded", 140, (7,)),
    )),
    "grant": ("Carry out a funded project", (
        Step("Agreement signed and filed", "The signed copy is in Company documents", 7),
        Step("Budget heads set up", "The grant's heads match the sanction letter", 14, (0,)),
        Step("First deliverable", "What the funder asked for first is handed over", 60, (1,)),
        Step("Progress report to the funder", "The funder confirmed it arrived", 90, (2,)),
        Step("Last deliverable", "Everything promised is handed over", 150, (3,)),
        Step("Statement of how the money was used", "It is certified as the agreement asks",
             170, (4,)),
        Step("Final report", "The funder accepted it", 180, (4, 5)),
    )),
    "pilot": ("Run a pilot with a customer", (
        Step("Scope and success agreed in writing", "The customer confirmed what counts as a "
             "success", 10),
        Step("Site visited", "The site assessment is recorded", 21, (0,)),
        Step("Permissions and insurance in place", "Each one that applies is filed, and an adviser "
             "confirmed the list", 45, (1,)),
        Step("Equipment ready", "It passed the check before use", 50, (1,)),
        Step("Pilot carried out", "The work was done and logged", 60, (2, 3)),
        Step("Results agreed with the customer", "They confirmed the results in writing",
             75, (4,)),
        Step("Decision on what follows", "A proposal, or a clear no, is recorded", 90, (5,)),
    )),
}  # fmt: skip
