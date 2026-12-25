"""Drafts that a person decides on, and posts by hand where a platform has no posting API."""

from __future__ import annotations

import hashlib
import html
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from . import compliance
from .auth import audit, current_user
from .common import require_editor
from .db import one, q

router = APIRouter(tags=["drafts"])

#: Channels a person posts to by hand.
MANUAL_CHANNELS = (
    "instagram",
    "threads",
    "youtube_short",
    "reels",
    "youtube",
    "reddit",
    "quora",
    "whatsapp",
    "medium",
    "hashnode",
    "manual",
    "blog",
)


def pending_count() -> int:
    return one("SELECT count(*) n FROM drafts WHERE status='pending'")["n"]


def visitor_hash(value: str | None) -> str:
    """A visitor's address or browser, so that clicks can be counted without keeping either."""
    return hashlib.sha256((value or "").encode()).hexdigest()[:24]


@router.get("/approvals", dependencies=[Depends(require_editor)])
def approvals():
    """Part of the one Review inbox, which lists these drafts beside social posts."""
    return RedirectResponse("/admin/pipeline/review#drafts", status_code=303)


@router.post("/approvals/{draft_id}", dependencies=[Depends(require_editor)])
async def decide(draft_id: int, request: Request):
    from .publishing import is_reviewer

    if not is_reviewer(current_user()):
        raise HTTPException(403, "A manager, admin or owner decides on drafts.")
    form = await request.form()
    action, body, subject = form.get("action"), form.get("body", ""), form.get("subject", "")
    if action == "approve":
        d = one("SELECT channel, kind FROM drafts WHERE id=%s", (draft_id,))
        if d is None:
            raise HTTPException(404, "No such draft.")
        res = compliance.check(body, d["channel"], d["kind"])
        if not res.ok:  # edits are re-checked
            raise HTTPException(400, f"Blocked by the content rules: {res.blocking}")
        q(
            "UPDATE drafts SET status='approved', body=%s, subject=%s, decided_at=now(), decided_by=%s WHERE id=%s",
            (res.fixed_text or body, subject, current_user()["id"], draft_id),
        )
    else:
        q(
            "UPDATE drafts SET status='rejected', decided_at=now(), decided_by=%s WHERE id=%s",
            (current_user()["id"], draft_id),
        )
    audit(f"draft_{'approved' if action == 'approve' else 'rejected'}", f"draft #{draft_id}")
    return RedirectResponse("/admin/pipeline/review#drafts", status_code=303)


def manual_cards() -> tuple[int, str]:
    """Approved drafts a person posts by hand (Quora, Medium, Hashnode, blog, ...), as cards.

    Rendered inside the one manual-posting queue (socialui.manual_queue).
    Returns (how many are due now, html)."""
    tz = os.getenv("DISPLAY_TZ", "Asia/Kolkata")
    rows = q(
        """SELECT d.*, to_char(d.scheduled_at AT TIME ZONE %s, 'DD Mon HH24:MI') sched,
                   (d.scheduled_at IS NOT NULL AND d.scheduled_at > now()) later
                FROM drafts d
                WHERE d.status='approved' AND d.channel = ANY(%s)
                ORDER BY d.scheduled_at NULLS FIRST, d.decided_at LIMIT 100""",
        (tz, list(MANUAL_CHANNELS)),
    )

    def card(r):
        return f"""<div class=card><div class=row style="justify-content:space-between"><span><span class=pill>{html.escape(r['channel'])}</span>
      <span class=muted>#{r['id']} · {r['kind']}</span></span>
      <span class=muted>{('Scheduled ' + r['sched']) if r['sched'] else ''}</span></div>
      <b>{html.escape(r['subject'] or '')}</b><textarea rows=8 onclick="this.select()">{html.escape(r['body'])}</textarea>
      <div class=row style="margin-top:8px"><button type=button class=ghost onclick="navigator.clipboard.writeText(this.closest('.card').querySelector('textarea').value);this.textContent='Copied'">Copy text</button>
      <form method=post action="/admin/manual/{r['id']}"><button class=ok>Mark posted</button></form></div></div>"""

    due = [r for r in rows if not r["later"]]
    later = [r for r in rows if r["later"]]
    out = "".join(card(r) for r in due) or "<div class='card muted'>Nothing waiting.</div>"
    if later:
        out += f"<h3>Scheduled for later ({len(later)})</h3>" + "".join(card(r) for r in later)
    return len(due), out


@router.get("/admin/manual", dependencies=[Depends(require_editor)])
def manual_queue():
    return RedirectResponse("/admin/social/manual-queue#drafts", status_code=303)


@router.post("/admin/manual/{draft_id}", dependencies=[Depends(require_editor)])
def manual_done(draft_id: int):
    d = one(
        """UPDATE drafts SET status='sent', sent_at=now()
                WHERE id=%s AND status='approved' RETURNING channel""",
        (draft_id,),
    )
    if d is None:
        raise HTTPException(409, "Only an approved draft can be marked as posted.")
    audit("marked_posted", f"draft #{draft_id} ({d['channel']})")
    return RedirectResponse("/admin/social/manual-queue#drafts", status_code=303)
