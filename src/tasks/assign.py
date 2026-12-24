"""Who gets a task: worked out from skills, room and days away, with the reason said.

Arithmetic only. It hands out work that nobody has; it never takes a task from
somebody who was chosen by a person.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import today
from src.core.access import leads
from src.core.enums import WorkPriority, WorkState
from src.core.identity import Principal
from src.core.models import Team, TeamMember, User, WorkItem
from src.core.permissions import MODULES
from src.core.work import CLOSED, FOLLOWS, notify, update_task
from src.database.types import utcnow
from src.projects.models import Project, ProjectMember
from src.tasks.models import Away

#: Who the choice is said to come from. It holds no permission.
ASSIGNER = Principal("task assigner")
#: Counted for a task without an estimate, so that many small ones still weigh something.
UNKNOWN_HOURS = 3
#: How far ahead room is looked at when a task has no date.
AHEAD = 14

#: The module a task belongs to, by the record it is about.
_AREAS = {
    "campaign": "sales", "sales_document": "sales", "sales_lead": "sales",
    "sales_account": "sales", "sales_opportunity": "sales", "order": "sales",
    "grant_application": "fundraising", "fundraising_round": "fundraising",
    "investor_target": "fundraising", "investor_firm": "fundraising",
    "data_room_link": "fundraising", "investor_meeting": "fundraising",
    "content_output": "marketing", "milestone": "projects", "project": "projects",
    "budget": "spending", "purchase": "spending", "bill": "finance",
    "company_document": "documents", "obligation": "compliance", "tax_paper": "tax",
}  # fmt: skip


def area_of(item: WorkItem) -> str | None:
    kind = item.subject_type or ""
    area = _AREAS.get(kind) or next((m for m in MODULES if kind.startswith(m)), None)
    return area or ("projects" if item.project_id else None)


def workdays(start: date, end: date) -> list[date]:
    """Monday to Friday, both ends included."""
    days = (start + timedelta(days=n) for n in range((end - start).days + 1))
    return [d for d in days if d.weekday() < 5]


@dataclass
class Load:
    user: User
    #: Hours the person can work between now and the end looked at.
    room: float
    #: Hours already promised in that time.
    taken: float
    tasks: int
    late: int
    away: list[tuple[date, date]]

    @property
    def free(self) -> float:
        return self.room - self.taken

    @property
    def share(self) -> float:
        return self.taken / self.room if self.room else float("inf")


def is_away(load: Load, start: date, end: date) -> bool:
    """Not there on any working day of the period."""
    days = workdays(start, end) or [end]
    return all(any(a <= d <= b for a, b in load.away) for d in days)


async def loads(
    session: AsyncSession, users: Iterable[User], until: date | None = None
) -> dict[int, Load]:
    """How full each person is until a day."""
    on = today()
    until = max(until or on + timedelta(days=AHEAD), on)
    users = {u.id: u for u in users}
    away: dict[int, list[tuple[date, date]]] = defaultdict(list)
    for row in await session.scalars(
        select(Away).where(Away.user_id.in_(users), Away.ends_on >= on).order_by(Away.starts_on)
    ):
        away[row.user_id].append((row.starts_on, row.ends_on))
    late_before = utcnow()
    found = {}
    rows = await session.execute(
        select(
            WorkItem.assignee_id,
            func.count(),
            func.coalesce(func.sum(func.coalesce(WorkItem.estimate_hours, UNKNOWN_HOURS)), 0),
            func.count().filter(WorkItem.due_at < late_before),
        )
        .where(
            WorkItem.assignee_id.in_(users), WorkItem.state.not_in(CLOSED),
            or_(WorkItem.due_at.is_(None),
                WorkItem.due_at < datetime.combine(until, datetime.min.time()) + timedelta(days=1)),
        )
        .group_by(WorkItem.assignee_id)
    )  # fmt: skip
    held = {user_id: (count, float(hours), late) for user_id, count, hours, late in rows}
    for user_id, user in users.items():
        count, hours, late = held.get(user_id, (0, 0.0, 0))
        there = [d for d in workdays(on, until) if not any(a <= d <= b for a, b in away[user_id])]
        found[user_id] = Load(
            user, len(there) * user.weekly_hours / 5, hours, count, late, away[user_id]
        )
    return found


async def _pool(session: AsyncSession, item: WorkItem) -> list[User]:
    """Who could be asked: the team, else the project's people, else the module's."""
    query = select(User).where(User.is_active.is_(True), User.weekly_hours > 0)
    if item.team_id:
        query = query.where(
            User.id.in_(select(TeamMember.user_id).where(TeamMember.team_id == item.team_id))
        )
    elif item.project_id:
        members = select(ProjectMember.user_id).where(ProjectMember.project_id == item.project_id)
        owner = select(Project.owner_id).where(Project.id == item.project_id)
        query = query.where(or_(User.id.in_(members), User.id.in_(owner)))
    area = area_of(item) if item.subject_type else None
    return [
        u for u in await session.scalars(query)
        if u.may_sign_in
        and (area is None or f"{area}.read" in u.permissions)
        # Outside professionals only look things over; they are not handed work.
        and any(p.endswith(".write") for p in u.permissions)
        and u.id != item.reviewer_id
    ]  # fmt: skip


async def suggest(session: AsyncSession, item: WorkItem) -> list[dict[str, Any]]:
    """The people who could take a task, best first, each with the reason."""
    on = today()
    until = max(item.due_at.date(), on) if item.due_at else on + timedelta(days=AHEAD)
    hours = float(item.estimate_hours or UNKNOWN_HOURS)
    wanted = {w.casefold() for w in item.labels or ()}
    ranked = []
    for load in (await loads(session, await _pool(session, item), until)).values():
        if is_away(load, on, until):
            continue
        fits = sorted(wanted & set(load.user.skills or ()))
        has_room = load.free >= hours
        why = [f"knows {', '.join(fits)}"] if fits else []
        why.append(f"{load.taken:.0f} of {load.room:.0f} hours taken until {until:%d %b}")
        if load.late:
            why.append(f"{load.late} late")
        ranked.append(
            ((not has_room, -len(fits), load.share, load.tasks, load.user.id),
             {"user_id": load.user.id, "full_name": load.user.full_name, "has_room": has_room,
              "why": "; ".join(why)})
        )  # fmt: skip
    return [entry for _, entry in sorted(ranked, key=lambda r: r[0])]


async def give_to_best(session: AsyncSession, item: WorkItem, by: Principal = ASSIGNER) -> bool:
    choices = await suggest(session, item)
    if not choices:
        return False
    best = choices[0]
    values = {"assignee_id": best["user_id"], "assigned_because": best["why"]}
    await update_task(session, item, values, by=by)
    return True


async def share_out(session: AsyncSession) -> dict[str, int]:
    """Bring work nobody has to the team that takes it, and to a person where that is on."""
    counts = {"to_teams": 0, "to_people": 0, "moved_on": 0}
    teams = {t.id: t for t in await session.scalars(select(Team).where(Team.is_active))}
    takes = {area: t for t in teams.values() for area in t.takes}
    projects = dict((await session.execute(select(Project.id, Project.team_id))).tuples().all())
    open_ = [WorkItem.state.not_in(CLOSED), WorkItem.kind.not_in(FOLLOWS),
             WorkItem.is_private.is_(False)]  # fmt: skip
    # Oldest and most pressing first, so that they get the room there is.
    weight = {p: n for n, p in enumerate(reversed(WorkPriority))}
    rows = list(
        await session.scalars(select(WorkItem).where(*open_, WorkItem.assignee_id.is_(None)))
    )
    rows.sort(key=lambda t: (weight[t.priority], t.due_at or datetime.max, t.id))
    for item in rows:
        if item.team_id is None:
            chosen = projects.get(item.project_id) or getattr(takes.get(area_of(item)), "id", None)
            if chosen in teams:
                await update_task(session, item, {"team_id": chosen}, by=ASSIGNER)
                counts["to_teams"] += 1
        team = teams.get(item.team_id)
        if team and team.assigns_itself:
            counts["to_people"] += await give_to_best(session, item)
    # What the platform gave to somebody who is now away, and nobody began.
    given = await session.scalars(
        select(WorkItem).where(
            *open_, WorkItem.assigned_because.is_not(None), WorkItem.assignee_id.is_not(None),
            WorkItem.state.in_([WorkState.READY, WorkState.BACKLOG]),
        )
    )  # fmt: skip
    given = list(given)
    held = await loads(
        session,
        await session.scalars(select(User).where(User.id.in_({t.assignee_id for t in given}))),
    )
    for item in given:
        load, on = held[item.assignee_id], today()
        until = max(item.due_at.date(), on) if item.due_at else on + timedelta(days=AHEAD)
        if load.user.may_sign_in and not is_away(load, on, until):
            continue
        choices = [c for c in await suggest(session, item) if c["user_id"] != item.assignee_id]
        if choices:
            why = f"{load.user.full_name} is away; {choices[0]['why']}"
            values = {"assignee_id": choices[0]["user_id"], "assigned_because": why}
            await update_task(session, item, values, by=ASSIGNER)
            counts["moved_on"] += 1
    return counts


async def escalate(session: AsyncSession) -> dict[str, int]:
    """Tell leads and those who asked about work that is stuck."""
    now = utcnow()
    counts = {"stuck": 0}
    lead_of: dict[int, set[int]] = defaultdict(set)
    team_lead: dict[int, int] = {}
    for team in await session.scalars(
        select(Team).where(Team.is_active, Team.lead_id.is_not(None))
    ):
        team_lead[team.id] = team.lead_id
        for user_id in await leads(session, team.lead_id):
            lead_of[user_id].add(team.lead_id)
    raisers = dict((await session.execute(select(User.email, User.id))).tuples().all())
    for item in list(
        await session.scalars(
            select(WorkItem).where(
                WorkItem.state.not_in(CLOSED),
                WorkItem.is_private.is_(False),
                WorkItem.kind != "document",
            )
        )
    ):
        says = None
        since = item.state_since or item.created_at
        pressing = item.priority in (WorkPriority.HIGH, WorkPriority.CRITICAL)
        late = item.due_at and now - item.due_at
        if item.state == WorkState.BLOCKED and now - since > timedelta(days=3):
            says, key = f"Blocked for {(now - since).days} days", f"blocked:{since:%Y%m%d%H%M}"
        elif late and late > timedelta(days=1 if pressing else 4):
            says, key = f"{late.days} days late", f"late:{item.due_at:%Y%m%d}"
        elif item.state == WorkState.REVIEW and now - since > timedelta(days=3):
            says, key = "Waits for review", f"review-waits:{since:%Y%m%d%H%M}"
        elif item.assignee_id is None and item.team_id and now - since > timedelta(days=1):
            says, key = "Nobody has taken it", "nobody"
        if not says:
            continue
        people = set(lead_of.get(item.assignee_id, ()))
        people |= {team_lead.get(item.team_id), raisers.get(item.created_by)}
        for user_id in people - {None, item.assignee_id}:
            counts["stuck"] += await notify(
                session, user_id, kind="escalation", message=f"{says}: {item.title}",
                link=f"#/tasks/{item.id}", dedupe_key=f"task:{item.id}:{key}",
            )  # fmt: skip
    return counts
