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
    #: The work it takes, as tasks for the project's team.
    tasks: tuple[str, ...] = ()


#: Starting points to change. The days are only an even spread, not a promise.
TEMPLATES: dict[str, tuple[str, tuple[Step, ...]]] = {
    "prototype": ("Build and show a prototype", (
        Step("Goals and limits agreed", "The founders signed off what this prototype must show", 7,
             (), ("Write down what it must show", "Agree what it need not do")),
        Step("Budget approved", "The budget of this project is active", 14, (0,),
             ("Get prices for the main parts", "Prepare the budget and ask for approval")),
        Step("Design ready to build", "The design review was held and its open points are closed",
             35, (0,)),
        Step("Parts ordered", "Every order on the parts list is placed", 42, (1, 2)),
        Step("Parts received and checked", "Every part is in and matches its order", 70, (3,)),
        Step("Prototype assembled", "It is complete and photographed", 91, (4,)),
        Step("Safety check before first use", "The checklist is signed by the person responsible",
             98, (5,)),
        Step("Tests done and written up", "The report shows each goal as met or not met",
             126, (6,)),
        Step("Demonstration held", "It was shown, and the feedback is recorded", 140, (7,),
             ("Choose whom to invite", "Prepare the place and a fallback", "Record the feedback")),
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
    "fundraise": ("Raise a funding round", (
        Step("Story and numbers agreed", "The founders agreed the amount, its use and the plan", 14,
             (), ("Agree the amount and what it pays for", "Bring the cash forecast up to date",
                  "List every claim in the deck with its evidence")),
        Step("Papers ready", "Everything on the diligence checklist is in the data room", 28, (0,),
             ("Finish the pitch deck", "Put accounts, cap table and agreements in the data room",
              "Have somebody outside read the deck")),
        Step("Investors chosen", "The first list is ranked and each has a way in", 28, (0,),
             ("Rank the investors on the list", "Ask for introductions")),
        Step("First meetings held", "Each meeting has a recorded outcome", 63, (1, 2),
             ("Prepare answers to hard questions", "Send what was promised after each meeting")),
        Step("Terms agreed", "A term sheet is signed", 105, (3,),
             ("Compare the terms on offer", "Have a lawyer read the term sheet")),
        Step("Money received", "It arrived at the bank and the filings are done", 150, (4,),
             ("Answer diligence questions", "Ask the company secretary for the filings needed")),
    )),
    "event": ("Take part in a fair or event", (
        Step("Taking part decided", "The cost and the goal are agreed", 7, (),
             ("Write down whom we want to meet there", "Get the costs of taking part")),
        Step("Place and travel booked", "The confirmations are filed", 21, (0,),
             ("Book the stand or tickets", "Book travel and stay")),
        Step("Material ready", "Everything shown was checked against the evidence", 45, (0,),
             ("Prepare the demonstration", "Order print material", "Arrange meetings beforehand")),
        Step("Event attended", "Every contact is recorded with where we met", 60, (1, 2),
             ("Record the contacts each evening",)),
        Step("Followed up", "Everyone we promised something has it", 70, (3,),
             ("Write to each contact", "Write down what we learned and whether to go again")),
    )),
    "launch": ("Tell the public about something new", (
        Step("Message agreed", "The facts and their evidence are approved", 7, (),
             ("Collect the facts and photographs", "Write the message in one page")),
        Step("Content approved", "Every text went through marketing approval", 21, (0,),
             ("Prepare the web page", "Prepare posts and email", "Prepare answers to questions")),
        Step("Published", "It is out and the links are recorded", 28, (1,),
             ("Publish and check every link",)),
        Step("Result written up", "The figures were compared with the goal", 56, (2,),
             ("Answer comments and questions", "Compare the result with the goal")),
    )),
    "company": ("Improve how the company works", (
        Step("Problem and goal agreed", "The person who asked confirmed both", 7, (),
             ("Write down what goes wrong today",)),
        Step("Solution chosen", "Cost, risk and alternatives were compared", 21, (0,),
             ("Compare at least two ways", "Ask the people it concerns")),
        Step("In use", "The people concerned work with it", 45, (1,),
             ("Try it with a small group", "Write the instructions")),
        Step("Checked", "The goal was compared with what happened", 75, (2,),
             ("Ask the users how it goes", "Decide what to change or keep")),
    )),
}  # fmt: skip
