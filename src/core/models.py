"""Models for identity, audit, approvals, tasks and notifications."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.enums import ApprovalState, WorkPriority, WorkState
from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow


class User(Base, Stamped):
    """A person who can sign in."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    #: Brute-force lockout. Held on the row so it applies across API workers.
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    roles: Mapped[list["UserRole"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def role_names(self) -> list[str]:
        return sorted(r.role for r in self.roles)


class UserRole(Base):
    """A role held by a user. Role definitions live in ``src.core.permissions``."""

    __tablename__ = "user_roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False)
    granted_by: Mapped[str] = mapped_column(String(320), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped["User"] = relationship(back_populates="roles")

    __table_args__ = (UniqueConstraint("user_id", "role", name="uq_user_role"),)


class UserSession(Base):
    """A signed-in session. Only a hash of the bearer token is stored."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuditEvent(Base):
    """Who changed what, and when. Append-only.

    On PostgreSQL a trigger rejects UPDATE and DELETE, so the guarantee does not
    depend on every future caller behaving.
    """

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    actor: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    #: False when the caller used the shared API key and only *claimed* a name.
    actor_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(140), nullable=False)
    #: ``{field: {"from": old, "to": new}}``; decimals as strings.
    changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id", "occurred_at"),)


AUDIT_GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql
"""
AUDIT_GUARD_TRIGGER = """
CREATE TRIGGER audit_events_guard BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()
"""
# "%" is DDL's own interpolation character; neither statement contains one.
for _statement in (AUDIT_GUARD_FUNCTION, AUDIT_GUARD_TRIGGER):
    event.listen(
        AuditEvent.__table__,
        "after_create",
        DDL(_statement).execute_if(dialect="postgresql"),
    )


class ApprovalPolicy(Base, Stamped):
    """How many approvals an action needs, from whom, above what amount.

    The matching policy is the one for the action with the highest
    ``min_amount`` not exceeding the request. With no policy configured the
    built-in default applies: one approver, who may not be the requester.
    """

    __tablename__ = "approval_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    min_amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    approvals_required: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: Off by default. A single-founder company has to turn it on knowingly.
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (UniqueConstraint("action", "min_amount", name="uq_policy_action_amount"),)


class ApprovalRequest(Base, Stamped):
    """A request for human authority over one exact piece of content."""

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    #: Permission an approver must hold.
    permission: Mapped[str] = mapped_column(String(100), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(140), nullable=False)
    #: SHA-256 of what is being approved. Compared again at execution.
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)

    state: Mapped[ApprovalState] = mapped_column(
        str_enum(ApprovalState), nullable=False, default=ApprovalState.PENDING, index=True
    )
    requested_by: Mapped[str] = mapped_column(String(320), nullable=False)
    approvals_required: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    decisions: Mapped[list["ApprovalDecision"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (Index("ix_approval_subject", "subject_type", "subject_id", "state"),)


class ApprovalDecision(Base):
    """One person's decision on a request."""

    __tablename__ = "approval_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    decided_by: Mapped[str] = mapped_column(String(320), nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    request: Mapped["ApprovalRequest"] = relationship(back_populates="decisions")

    # One vote each: the database refuses a second approval by the same person.
    __table_args__ = (UniqueConstraint("request_id", "decided_by", name="uq_decision_once"),)


class WorkItem(Base, Stamped):
    """A task assigned to a person, optionally about some record.

    Follow-ups, manual LinkedIn actions and approvals chasing live here.
    A milestone's deadline is kept in ``src.projects``; its task follows it.
    """

    __tablename__ = "work_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False, default="task", index=True)
    state: Mapped[WorkState] = mapped_column(
        str_enum(WorkState), nullable=False, default=WorkState.READY, index=True
    )
    priority: Mapped[WorkPriority] = mapped_column(
        str_enum(WorkPriority), nullable=False, default=WorkPriority.MEDIUM
    )
    assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    subject_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(140), nullable=True)
    acceptance_criteria: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Required to complete an item that has acceptance criteria.
    completion_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    #: Set by automations so re-running one cannot create the task twice.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)

    __table_args__ = (Index("ix_work_subject", "subject_type", "subject_id"),)


class Notification(Base):
    """An in-app notice for one user."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: One notice per user per event, however often the sweep runs.
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_notification_once"),
        Index("ix_notification_unread", "user_id", "read_at"),
    )
