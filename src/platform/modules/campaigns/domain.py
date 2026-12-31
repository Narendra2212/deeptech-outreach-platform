"""Pure Email Campaigns domain entities & invariants.

Clean Architecture rule:
- ZERO SQLAlchemy, ZERO FastAPI, ZERO infrastructure imports.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from src.platform.errors import ConflictError, ValidationError


def content_sha256(subject: str, body_text: str) -> str:
    """Deterministic SHA-256 binding an approval to exact message subject + body."""
    return hashlib.sha256(f"{subject}\n{body_text}".encode("utf-8")).hexdigest()

AudienceType = Literal["customers", "investors"]
CampaignStateType = Literal["draft", "pending_approval", "active", "paused", "finished", "cancelled"]
SendingModeType = Literal["draft_only", "approval", "controlled"]

AUDIENCE_AREA: dict[AudienceType, str] = {
    "customers": "sales",
    "investors": "fundraising",
}

ALLOWED_TRANSITIONS: dict[CampaignStateType, set[CampaignStateType]] = {
    "draft": {"pending_approval", "cancelled"},
    "pending_approval": {"draft", "active", "cancelled"},
    "active": {"paused", "finished", "cancelled"},
    "paused": {"active", "cancelled"},
    "finished": set(),
    "cancelled": set(),
}


@dataclass(frozen=True, slots=True)
class CampaignStepVO:
    """Immutable value object for a single sequence step."""

    position: int
    wait_days: int
    subject: str | None
    body: str

    def __post_init__(self) -> None:
        if self.position < 1 or self.position > 10:
            raise ValidationError("Step position must be between 1 and 10.")
        if self.wait_days < 0 or self.wait_days > 90:
            raise ValidationError("Step wait_days must be between 0 and 90.")
        if not self.body.strip():
            raise ValidationError("Step body cannot be empty.")


@dataclass(slots=True)
class CampaignEntity:
    """Aggregate root for an email campaign."""

    id: int | None
    name: str
    audience: AudienceType
    sender_name: str
    created_by: str
    state: CampaignStateType = "draft"
    daily_limit: int = 20
    round_id: int | None = None
    then_nurture: bool = False
    paused_reason: str | None = None
    approved_by: str | None = None
    started_at: datetime | None = None
    brief: dict | None = None
    steps: list[CampaignStepVO] = field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValidationError("Campaign name cannot be empty.")
        if self.daily_limit < 1 or self.daily_limit > 50:
            raise ValidationError("daily_limit must be between 1 and 50.")
        if self.audience == "investors" and self.round_id is None:
            # Allowed when drafting before linking a round, enforced on submit if needed.
            pass

    @property
    def area(self) -> str:
        return AUDIENCE_AREA[self.audience]

    def transition_to(self, target: CampaignStateType, *, reason: str | None = None, actor: str | None = None) -> None:
        allowed = ALLOWED_TRANSITIONS.get(self.state, set())
        if target not in allowed:
            raise ConflictError(
                f"Cannot transition campaign from '{self.state}' to '{target}'."
            )
        if target == "pending_approval" and len(self.steps) == 0:
            raise ValidationError("Add at least one email step before submitting for approval.")
        if target in {"paused", "cancelled"} and (not reason or len(reason.strip()) < 3):
            raise ValidationError(f"A reason (at least 3 characters) is required to set state '{target}'.")

        self.state = target
        if target == "paused":
            self.paused_reason = reason
        elif target == "active":
            self.paused_reason = None
            if actor:
                self.approved_by = actor
            if self.started_at is None:
                self.started_at = datetime.utcnow()

    def assert_dispatchable(self, *, dry_run: bool = False) -> None:
        """Enforce HITL invariant: live sends require an approved, active campaign."""
        if dry_run:
            if self.state in {"finished", "cancelled"}:
                raise ConflictError(f"Cannot dry-run emails while campaign is '{self.state}'.")
            return
        if self.state != "active":
            raise ConflictError(
                f"Campaign must be 'active' before live dispatch (current state: '{self.state}'). "
                "Submit and approve the campaign as a human first."
            )
        if not self.approved_by:
            raise ConflictError(
                "Campaign is missing human approval (approved_by). Approve and start before dispatch."
            )


@dataclass(slots=True)
class DispatchJobEntity:
    """Async dispatch job tracked in PostgreSQL and returned with HTTP 202."""

    id: int | None
    campaign_id: int
    requested_by: str
    dry_run: bool = False
    limit: int = 20
    idempotency_key: str | None = None
    status: Literal["queued", "running", "completed", "failed", "ambiguous"] = "queued"
    attempted: int = 0
    sent: int = 0
    failed: int = 0
    ambiguous: int = 0
    skipped_suppressed: int = 0
    provider: str | None = None
    error_detail: str | None = None
    results: list[dict] = field(default_factory=list)
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(slots=True)
class SuppressionEntity:
    id: int | None
    scope: Literal["email", "domain"]
    value: str
    reason: str
    is_active: bool = True
    created_at: datetime | None = None


@dataclass(slots=True)
class SendingPolicyEntity:
    area: Literal["sales", "fundraising"]
    mode: SendingModeType
    new_people_a_day: int
    reason: str
    changed_by: str
    changed_at: datetime


@dataclass(slots=True)
class EmailTrackingRecord:
    """Normalized per-email delivery & revert tracking view."""

    recipient_id: int
    message_id: int | None
    full_name: str
    email: str
    organization: str
    role: str | None
    step: int
    subject: str
    body_preview: str
    status: Literal["queued", "sent", "failed", "ambiguous", "reverted", "suppressed"] = "queued"
    body_text: str = ""
    note: str | None = None
    is_approved: bool = False
    approved_by: str | None = None
    approved_at: datetime | None = None
    sent_at: datetime | None = None
    provider: str | None = None
    provider_message_id: str | None = None
    thread_id: str | None = None
    reverted: bool = False
    reply_class: str | None = None
    replied_at: datetime | None = None
    reply_snippet: str | None = None
    error_detail: str | None = None

