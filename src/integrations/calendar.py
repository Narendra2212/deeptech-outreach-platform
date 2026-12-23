"""Google Calendar, through the same Google consent as Gmail.

Used only when a person asks for it. Creating an event uses an identifier we
choose, so asking twice, or asking again after a timeout, cannot book twice.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from src.integrations.gmail import GmailAuthError, GmailClient, GmailTransientError

API = "https://www.googleapis.com/calendar/v3"


def event_id(kind: str, number: int, made_at: datetime) -> str:
    """Google allows the letters a to v and digits, so hexadecimal is safe."""
    return hashlib.sha256(f"{kind}:{number}:{made_at.isoformat()}".encode()).hexdigest()[:40]


def _utc(value: datetime) -> str:
    return value.replace(microsecond=0, tzinfo=None).isoformat() + "Z"


class GoogleCalendar:
    def __init__(self, google: GmailClient):
        self.google = google

    async def _need(self, ability: str) -> None:
        if not await self.google.able_to(ability):
            raise GmailAuthError(
                "Google Calendar has not been allowed. Give consent again with calendar.events "
                "and calendar.freebusy added, then save the new refresh token in Settings."
            )

    async def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        """When the calendar's owner is taken, in UTC. Titles are not read."""
        await self._need("freebusy")
        body = {"timeMin": _utc(start), "timeMax": _utc(end), "items": [{"id": "primary"}]}
        answer = await self.google._call("POST", f"{API}/freeBusy", json=body)
        return [
            tuple(
                datetime.fromisoformat(period[k].replace("Z", "+00:00")).replace(tzinfo=None)
                for k in ("start", "end")
            )
            for period in answer["calendars"]["primary"].get("busy", [])
        ]

    async def put(
        self,
        *,
        id: str,
        title: str,
        starts_at: datetime,
        ends_at: datetime,
        location: str | None,
        description: str | None,
        guests: list[str],
    ) -> dict[str, Any]:
        """Create the event, or bring the existing one up to date."""
        await self._need("calendar")
        body = {
            "summary": title,
            "start": {"dateTime": _utc(starts_at)},
            "end": {"dateTime": _utc(ends_at)},
            "location": location or "",
            "description": description or "",
            "attendees": [{"email": g} for g in guests],
            "status": "confirmed",
        }
        params = {"sendUpdates": "all" if guests else "none"}
        events = f"{API}/calendars/primary/events"
        try:
            return await self.google._call("POST", events, params=params, json={**body, "id": id})
        except GmailTransientError:
            # Already there, or the first answer was lost. Either way this settles it.
            return await self.google._call("PATCH", f"{events}/{id}", params=params, json=body)

    async def cancel(self, id: str, *, tell_guests: bool) -> None:
        await self._need("calendar")
        await self.google._call(
            "PATCH",
            f"{API}/calendars/primary/events/{id}",
            params={"sendUpdates": "all" if tell_guests else "none"},
            json={"status": "cancelled"},
        )
