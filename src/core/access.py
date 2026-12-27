"""Teams, and who may do what beyond their roles.

Two rules hold everywhere: nobody gives a permission they do not hold, and
nobody gives one to themselves.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import apply_changes, record
from src.core.enums import GrantStage
from src.core.identity import IdentityError, Principal
from src.core.models import AccessEvent, AccessGrant, Team, TeamMember, User, WorkItem
from src.core.permissions import ALL_PERMISSIONS, MODULES, ROLES
from src.core.work import CLOSED, FOLLOWS, notify, notify_permission, notify_user_named, update_task
from src.database.types import utcnow

LEVELS = {"read": "view", "write": "work", "approve": "approve"}
#: Not signed in for this long: worth asking whether the account is still needed.
QUIET = timedelta(days=60)
SOON = timedelta(days=7)
#: More failed sign-ins in a day than forgetful people make.
MANY_FAILURES = 20


def level(permissions: Iterable[str], module: str) -> list[str]:
    """What somebody may do in one module, in plain words."""
    return [word for action, word in LEVELS.items() if f"{module}.{action}" in permissions]


class Access:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    def _in_charge(self) -> None:
        self.by.require("admin.write")
        if not self.by.verified:
            raise IdentityError("Sign in as a person with access to manage users")

    def _holds(self, permissions: Iterable[str]) -> None:
        if excess := set(permissions) - self.by.permissions:
            raise IdentityError(
                f"You cannot grant permissions you do not hold: {', '.join(sorted(excess))}"
            )

    async def _person(self, user_id: int) -> User:
        user = await self.session.get(User, user_id)
        if user is None or not user.is_active:
            raise IdentityError("Choose someone with an active account")
        return user

    # -- teams ---------------------------------------------------------------------

    async def team(self, team_id: int) -> Team:
        item = await self.session.get(Team, team_id)
        if item is None:
            raise LookupError(f"No team {team_id}")
        return item

    async def teams(self) -> list[tuple[Team, list[User]]]:
        members: dict[int, list[User]] = {}
        for team_id, user in await self.session.execute(
            select(TeamMember.team_id, User)
            .join(User, User.id == TeamMember.user_id)
            .order_by(User.full_name)
        ):
            members.setdefault(team_id, []).append(user)
        rows = await self.session.scalars(select(Team).order_by(Team.name))
        return [(t, members.get(t.id, [])) for t in rows]

    async def _check_team(self, values: dict[str, Any], item: Team | None = None) -> None:
        if values.get("lead_id"):
            await self._person(values["lead_id"])
        if unknown := set(values.get("takes") or ()) - set(MODULES):
            raise IdentityError(f"No such area: {', '.join(sorted(unknown))}")
        if "name" in values:
            taken = await self.session.scalar(select(Team.id).where(Team.name == values["name"]))
            if taken and (item is None or taken != item.id):
                raise IdentityError("There is already a team with this name")
        held = select(Team).where(Team.is_active)
        for other in await self.session.scalars(held):
            both = set(other.takes) & set(values.get("takes") or ())
            if both and (item is None or other.id != item.id):
                raise IdentityError(f"{other.name} already takes {', '.join(sorted(both))}")

    async def add_team(self, values: dict[str, Any], members: Iterable[int] = ()) -> Team:
        self._in_charge()
        await self._check_team(values)
        item = Team(**values)
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item, ["grants"])
        record(self.session, self.by, "team.added", "team", item.id, {"name": {"to": item.name}})
        for user_id in dict.fromkeys([*members, *([item.lead_id] if item.lead_id else [])]):
            await self.add_member(item.id, await self._person(user_id))
        return item

    async def change_team(self, item: Team, values: dict[str, Any]) -> Team:
        self._in_charge()
        await self._check_team(values, item)
        if values.get("is_active") and not item.is_active:
            # Opening it again gives the members what the team was given.
            await self.check_team_grants(item.id)
        if changes := apply_changes(item, values):
            record(self.session, self.by, "team.changed", "team", item.id, changes)
        await self.session.flush()
        if changes.get("lead_id", {}).get("to"):
            await self.add_member(item.id, await self._person(item.lead_id))
        return item

    async def check_team_grants(self, team_id: int) -> Team:
        """Being put in a team gives what the team was given."""
        item = await self.team(team_id)
        self._holds(g.permission for g in item.grants if g.is_live)
        return item

    async def add_member(self, team_id: int, user: User) -> None:
        self._in_charge()
        item = await self.check_team_grants(team_id)
        if await self.session.get(TeamMember, (team_id, user.id)):
            return
        if user.id == self.by.user_id and any(g.is_live for g in item.grants):
            self._not_oneself()
        self.session.add(TeamMember(team_id=team_id, user_id=user.id, added_by=self.by.name))
        await self.session.flush()
        record(self.session, self.by, "team.member_added", "team", team_id,
               {"member": {"to": user.email}})  # fmt: skip
        await notify(
            self.session, user.id, kind="team", message=f"You are now in the team {item.name}",
            link="#/team", dedupe_key=f"team:{team_id}:joined:{utcnow():%Y%m%d%H%M%S}",
        )  # fmt: skip

    def _not_oneself(self) -> None:
        # A founder holds everything already, so this never stands in their way.
        if self.by.permissions != ALL_PERMISSIONS:
            raise IdentityError("Somebody else has to give you access")

    async def drop_member(self, team_id: int, user_id: int) -> None:
        self._in_charge()
        item = await self.team(team_id)
        held = await self.session.get(TeamMember, (team_id, user_id))
        if held is None:
            raise LookupError("That person is not in the team")
        if item.lead_id == user_id:
            raise IdentityError("Choose another lead first")
        await self.session.delete(held)
        await self.session.flush()
        record(self.session, self.by, "team.member_removed", "team", team_id,
               {"member": {"from": user_id}})  # fmt: skip

    # -- grants ----------------------------------------------------------------------

    @staticmethod
    def _known(permission: str) -> None:
        if permission not in ALL_PERMISSIONS:
            raise IdentityError(f"No such permission: {permission}")

    async def ask(self, permission: str, reason: str, ends_on: date | None) -> AccessGrant:
        """Somebody needs more than they have. Whoever holds it can say yes."""
        self._known(permission)
        if not self.by.verified:
            raise IdentityError("Sign in with your own account to ask")
        if self.by.can(permission):
            raise IdentityError("You have this already")
        self._day(ends_on)
        held = await self.session.scalar(
            select(AccessGrant.id).where(
                AccessGrant.user_id == self.by.user_id,
                AccessGrant.permission == permission, AccessGrant.stage == GrantStage.ASKED,
            )
        )  # fmt: skip
        if held:
            raise IdentityError("You asked for this already")
        item = AccessGrant(
            user_id=self.by.user_id, permission=permission, reason=reason, ends_on=ends_on,
            stage=GrantStage.ASKED, asked_by=self.by.name,
        )  # fmt: skip
        self.session.add(item)
        await self.session.flush()
        record(self.session, self.by, "access.asked", "access_grant", item.id,
               {"permission": {"to": permission}}, reason)  # fmt: skip
        await notify_permission(
            self.session, "admin.write", exclude=self.by.name, kind="access",
            message=f"{self.by.name} asks for {permission}: {reason[:200]}",
            link="#/admin/access", dedupe_key=f"access:{item.id}",
        )  # fmt: skip
        return item

    @staticmethod
    def _day(ends_on: date | None) -> None:
        if ends_on and ends_on < utcnow().date():
            raise IdentityError("The last day is in the past")

    async def _may_give(self, permission: str, user_id: int | None, team_id: int | None) -> None:
        self._in_charge()
        self._known(permission)
        self._holds([permission])
        if user_id == self.by.user_id and user_id:
            self._not_oneself()
        if team_id and await self.session.get(TeamMember, (team_id, self.by.user_id)):
            self._not_oneself()

    async def give(
        self, permission: str, reason: str, *,
        user_id: int | None = None, team_id: int | None = None, ends_on: date | None = None,
    ) -> AccessGrant:  # fmt: skip
        if (user_id is None) == (team_id is None):
            raise IdentityError("Choose a person or a team")
        await self._may_give(permission, user_id, team_id)
        self._day(ends_on)
        if user_id:
            await self._person(user_id)
        else:
            await self.team(team_id)
        same = await self.session.scalars(
            select(AccessGrant).where(
                AccessGrant.permission == permission, AccessGrant.stage == GrantStage.ACTIVE,
                AccessGrant.user_id == user_id if user_id else AccessGrant.team_id == team_id,
            )
        )  # fmt: skip
        if any(g.is_live for g in same):
            raise IdentityError("They have been given this already")
        item = AccessGrant(
            user_id=user_id, team_id=team_id, permission=permission, reason=reason,
            ends_on=ends_on, stage=GrantStage.ACTIVE, asked_by=self.by.name,
            decided_by=self.by.name, decided_at=utcnow(),
        )  # fmt: skip
        self.session.add(item)
        await self.session.flush()
        await self._given(item, reason)
        return item

    async def _given(self, item: AccessGrant, reason: str) -> None:
        changes = {"permission": {"to": item.permission}, "ends_on": {"to": item.ends_on},
                   "user": {"to": item.user_id}, "team": {"to": item.team_id}}  # fmt: skip
        record(self.session, self.by, "access.given", "access_grant", item.id, changes, reason)
        if item.user_id:
            until = f" until {item.ends_on}" if item.ends_on else ""
            await notify(
                self.session, item.user_id, kind="access", link="#/account",
                message=f"You may now use {item.permission}{until}",
                dedupe_key=f"access:{item.id}:given",
            )  # fmt: skip

    async def grant(self, grant_id: int) -> AccessGrant:
        item = await self.session.get(AccessGrant, grant_id, with_for_update=True)
        if item is None:
            raise LookupError(f"No grant {grant_id}")
        return item

    async def answer(
        self, item: AccessGrant, accept: bool, ends_on: date | None, reason: str | None
    ) -> AccessGrant:
        if item.stage != GrantStage.ASKED:
            raise IdentityError("This was answered already")
        self._in_charge()
        if accept:
            await self._may_give(item.permission, item.user_id, item.team_id)
            self._day(ends_on or item.ends_on)
            item.ends_on = ends_on or item.ends_on
        item.stage = GrantStage.ACTIVE if accept else GrantStage.REFUSED
        item.decided_by, item.decided_at = self.by.name, utcnow()
        await self.session.flush()
        if accept:
            await self._given(item, reason or item.reason)
        else:
            record(self.session, self.by, "access.refused", "access_grant", item.id, None, reason)
            await notify_user_named(
                self.session, item.asked_by, kind="access", link="#/account",
                message=f"Not given: {item.permission}. {reason or ''}".strip(),
                dedupe_key=f"access:{item.id}:refused",
            )  # fmt: skip
        return item

    async def end(self, item: AccessGrant, reason: str) -> AccessGrant:
        self._in_charge()
        if item.stage != GrantStage.ACTIVE:
            raise IdentityError("This is not in force")
        item.stage = GrantStage.ENDED
        record(self.session, self.by, "access.ended", "access_grant", item.id,
               {"permission": {"from": item.permission}}, reason)  # fmt: skip
        await self.session.flush()
        return item

    async def grants(self) -> list[AccessGrant]:
        rows = await self.session.scalars(
            select(AccessGrant)
            .where(AccessGrant.stage.in_([GrantStage.ASKED, GrantStage.ACTIVE]))
            .order_by(AccessGrant.id.desc())
        )
        return [g for g in rows if g.is_live or g.stage == GrantStage.ASKED]

    # -- who can access what -------------------------------------------------------------

    async def matrix(self) -> dict[str, Any]:
        users = await self.session.scalars(
            select(User).where(User.is_active.is_(True)).order_by(User.full_name)
        )
        people = []
        for user in users:
            held = user.permissions
            people.append({
                "id": user.id, "name": user.full_name, "email": user.email,
                "roles": user.role_names, "teams": sorted(m.team.name for m in user.memberships),
                "modules": {m: level(held, m) for m in MODULES},
                "extra": sorted({
                    f"{g.permission} ({'team ' + t if t else 'given'}"
                    f"{', until ' + str(g.ends_on) if g.ends_on else ''})"
                    for g, t in [*((g, "") for g in user.grants),
                                 *((g, m.team.name) for m in user.memberships
                                   if m.team.is_active for g in m.team.grants)]
                    if g.is_live
                }),
            })  # fmt: skip
        roles = [{"role": role, "modules": {m: level(p, m) for m in MODULES}}
                 for role, p in sorted(ROLES.items())]  # fmt: skip
        return {"modules": list(MODULES), "people": people, "roles": roles}

    # -- somebody leaves ---------------------------------------------------------------------

    async def hand_over(self, user: User, to_id: int | None) -> dict[str, int]:
        """Give one person's open tasks to another, or back to everyone's list.

        Tasks that follow a record stay with it: their owner is changed there.
        """
        self._in_charge()
        if to_id:
            if to_id == user.id:
                raise IdentityError("Choose somebody else")
            await self._person(to_id)
        rows = await self.session.scalars(
            select(WorkItem).where(
                WorkItem.assignee_id == user.id, WorkItem.state.not_in(CLOSED),
            )
        )  # fmt: skip
        counts = {"moved": 0, "to_change_at_the_record": 0, "private": 0}
        for item in list(rows):
            if item.is_private:
                # Handing it on would show it to somebody it was kept from.
                counts["private"] += 1
                continue
            if item.kind in FOLLOWS:
                counts["to_change_at_the_record"] += 1
                continue
            await update_task(self.session, item, {"assignee_id": to_id}, by=self.by)
            counts["moved"] += 1
        record(self.session, self.by, "user.handed_over", "user", user.id,
               {"to": {"to": to_id}, "tasks": {"to": counts["moved"]}})  # fmt: skip
        return counts


async def leads(session: AsyncSession, user_id: int | None) -> set[int]:
    """Everyone in the teams this person leads."""
    if user_id is None:
        return set()
    return set(
        await session.scalars(
            select(TeamMember.user_id)
            .join(Team, Team.id == TeamMember.team_id)
            .where(Team.lead_id == user_id, Team.is_active)
        )
    )


async def review(session: AsyncSession) -> dict[str, int]:
    """Reminders about access that ends or is no longer used. Changes nothing."""
    today = utcnow().date()
    told = 0
    rows = await session.scalars(
        select(AccessGrant).where(
            AccessGrant.stage == GrantStage.ACTIVE, AccessGrant.user_id.is_not(None),
            AccessGrant.ends_on.between(today, today + SOON),
        )
    )  # fmt: skip
    for item in list(rows):
        told += await notify(
            session, item.user_id, kind="access", link="#/account",
            message=f"Your access to {item.permission} ends on {item.ends_on}",
            dedupe_key=f"access:{item.id}:ends:{item.ends_on}",
        )  # fmt: skip
    ending = await session.scalars(
        select(User).where(User.is_active, User.access_ends_on.between(today, today + SOON))
    )
    for user in list(ending):
        told += await notify_permission(
            session, "admin.write", kind="access", link="#/admin",
            message=f"{user.full_name}'s access ends on {user.access_ends_on}. "
                    "Hand over their tasks, or give them a later day.",
            dedupe_key=f"user:{user.id}:ends:{user.access_ends_on}",
        )  # fmt: skip
    quiet = list(
        await session.scalars(
            select(User).where(
                User.is_active,
                func.coalesce(User.last_login_at, User.created_at) < utcnow() - QUIET,
            )
        )
    )
    extra = await session.scalar(
        select(func.count()).select_from(AccessGrant).where(
            AccessGrant.stage == GrantStage.ACTIVE, AccessGrant.ends_on.is_(None),
        )
    )  # fmt: skip
    if quiet or extra:
        parts = [f"{len(quiet)} account{'s' * (len(quiet) > 1)} not used for two months"] * bool(
            quiet
        ) + [f"{extra} extra permission{'s' * (extra > 1)} without an end"] * bool(extra)
        told += await notify_permission(
            session, "admin.write", kind="access", link="#/admin/access",
            message=f"Look over who has access: {' and '.join(parts)}.",
            dedupe_key=f"access-review:{today:%Y}-{(today.month - 1) // 3}",
        )  # fmt: skip
    return {"told": told}


async def protect(session: AsyncSession) -> dict[str, int]:
    """Once a month, ask people with real authority to add the second step."""
    told = 0
    for user in list(
        await session.scalars(select(User).where(User.is_active, User.totp_confirmed_at.is_(None)))
    ):
        if any(p.endswith(".approve") for p in user.permissions):
            told += await notify(
                session, user.id, kind="security", link="#/account",
                message="You can approve things here. Protect your account with a second "
                        "sign-in step.",
                dedupe_key=f"second-step:{utcnow():%Y%m}",
            )  # fmt: skip
    return {"told": told}


async def watch_sign_ins(session: AsyncSession) -> dict[str, int]:
    """Tell administrators when somebody seems to be trying passwords. Once a day at most."""
    failed, addresses = await failed_sign_ins(session)
    if failed < MANY_FAILURES:
        return {"told": 0}
    told = await notify_permission(
        session, "admin.write", kind="security", link="#/admin/security",
        message=f"{failed} failed sign-ins in the last day, from {addresses} "
                f"address{'es' * (addresses != 1)}. Accounts lock by themselves; look whether "
                "they were yours.",
        dedupe_key=f"failed-sign-ins:{utcnow():%Y%m%d}",
    )  # fmt: skip
    return {"told": told}


async def failed_sign_ins(session: AsyncSession) -> tuple[int, int]:
    """In the last day: how many, and from how many addresses."""
    row = await session.execute(
        select(func.count(), func.count(AccessEvent.address.distinct())).where(
            AccessEvent.kind == "sign_in", AccessEvent.ok.is_(False),
            AccessEvent.at > utcnow() - timedelta(days=1),
        )
    )  # fmt: skip
    failed, addresses = row.one()
    return failed, addresses


__all__ = [
    "Access",
    "failed_sign_ins",
    "leads",
    "level",
    "protect",
    "review",
    "watch_sign_ins",
]
