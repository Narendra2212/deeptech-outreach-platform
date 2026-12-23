"""How far each side of the business may go without a person approving.

* Draft only: nothing leaves this platform. Messages can be put in Gmail's
  Drafts for a person to send.
* Approval: the default. A person approves the exact text of every message.
* Controlled: an approved campaign may also add people who meet its conditions
  and write to them with its approved text. Every other rule still applies.

Turning on controlled sending needs a second person's approval, and any member
of the team can turn it off at once.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.approvals import ApprovalService
from src.core.audit import record
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.database.models import OutreachMessage
from src.database.types import utcnow
from src.outreach.models import SendingMode, SendingPolicy
from src.outreach.sending import OutreachGuardError

AREAS = ("fundraising", "sales")
AUTONOMY = "sending.autonomy"
MAX_AUTOMATIC_A_DAY = 25


def area_of(message: OutreachMessage) -> str:
    return "sales" if message.sales_contact_id else "fundraising"


async def policy_for(session: AsyncSession, area: str) -> SendingPolicy:
    """The stored policy, or approval of everything where none is stored."""
    return await session.get(SendingPolicy, area) or SendingPolicy(
        area=area, mode=SendingMode.APPROVAL, new_people_a_day=5
    )


async def modes(session: AsyncSession) -> dict[str, SendingMode]:
    stored = {p.area: p.mode for p in await session.scalars(select(SendingPolicy))}
    return {area: stored.get(area, SendingMode.APPROVAL) for area in AREAS}


async def check_may_send(session: AsyncSession, area: str) -> None:
    if (await policy_for(session, area)).mode == SendingMode.DRAFT_ONLY:
        raise OutreachGuardError(
            f"Sending is set to draft only for {area}. Put it in Gmail's drafts instead."
        )


class Policies:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    @staticmethod
    def _content(area: str, new_people_a_day: int) -> dict[str, Any]:
        return {"area": area, "mode": "controlled", "new_people_a_day": new_people_a_day}

    async def set(
        self, area: str, mode: SendingMode, reason: str, new_people_a_day: int = 5
    ) -> tuple[SendingPolicy, ApprovalRequest | None]:
        """Change the mode, or ask for approval if it is to act on its own."""
        self.by.require(f"{area}.write")
        if not 1 <= new_people_a_day <= MAX_AUTOMATIC_A_DAY:
            raise OutreachGuardError(f"Choose 1 to {MAX_AUTOMATIC_A_DAY} new people a day")
        current = await policy_for(self.session, area)
        if mode == SendingMode.CONTROLLED:
            request = await ApprovalService(self.session).request(
                action=AUTONOMY,
                permission=f"{area}.approve",
                subject_type="sending_policy",
                subject_id=area,
                content=self._content(area, new_people_a_day),
                summary=f"Let approved {area} campaigns write to up to {new_people_a_day} new "
                f"people a day without approving each message. Reason: {reason}",
                by=self.by,
            )
            return current, request
        if current.mode == SendingMode.DRAFT_ONLY and mode == SendingMode.APPROVAL:
            self.by.require(f"{area}.approve")
        return await self._store(area, mode, reason, new_people_a_day), None

    async def enact(self, area: str, new_people_a_day: int) -> SendingPolicy:
        """Turn on controlled sending once someone else has approved it."""
        self.by.require(f"{area}.write")
        request = await ApprovalService(self.session).consume(
            action=AUTONOMY,
            subject_type="sending_policy",
            subject_id=area,
            content=self._content(area, new_people_a_day),
        )
        return await self._store(
            area, SendingMode.CONTROLLED, f"Approval {request.id}", new_people_a_day
        )

    async def _store(self, area, mode, reason, new_people_a_day) -> SendingPolicy:
        policy = await policy_for(self.session, area)
        before = policy.mode
        policy.mode, policy.new_people_a_day = mode, new_people_a_day
        policy.reason, policy.changed_by, policy.changed_at = reason, self.by.name, utcnow()
        self.session.add(policy)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "sending.mode",
            "sending_policy",
            area,
            {"mode": {"from": before, "to": mode}, "new_people_a_day": {"to": new_people_a_day}},
            reason,
        )
        return policy
