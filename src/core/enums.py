"""Vocabularies for the platform foundation."""

from enum import StrEnum


class ApprovalState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    #: The subject changed after the request was raised, so consent given to
    #: the old content no longer means anything.
    SUPERSEDED = "superseded"
    #: The approved action was carried out. An approval is spent once.
    EXECUTED = "executed"


class GrantStage(StrEnum):
    #: The person asked for it. Somebody who holds it decides.
    ASKED = "asked"
    ACTIVE = "active"
    REFUSED = "refused"
    ENDED = "ended"


class WorkState(StrEnum):
    BACKLOG = "backlog"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    REVIEW = "review"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class WorkPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
