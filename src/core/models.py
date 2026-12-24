"""Models for identity, audit, approvals, tasks and notifications."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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

from src.core.enums import ApprovalState, GrantStage, WorkPriority, WorkState
from src.core.permissions import permissions_for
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

    #: When the person showed that the address is theirs.
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: The secret of the second sign-in step, encrypted. In use once confirmed.
    totp_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: The last code accepted, so that one seen over a shoulder works only once.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    #: For people who are here for a limited time. After this day they cannot sign in.
    access_ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    job_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: What they can take on, compared with the labels of a task.
    skills: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    weekly_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=40, server_default="40"
    )
    #: A copy of the morning brief by email. Off until the person asks for it.
    wants_mail: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    roles: Mapped[list["UserRole"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    grants: Mapped[list["AccessGrant"]] = relationship(
        lazy="selectin", foreign_keys="AccessGrant.user_id", viewonly=True
    )
    memberships: Mapped[list["TeamMember"]] = relationship(lazy="selectin", viewonly=True)

    @property
    def role_names(self) -> list[str]:
        return sorted(r.role for r in self.roles)

    @property
    def permissions(self) -> frozenset[str]:
        """Everything this person may do: roles, own grants, and grants to their teams."""
        teams = [m.team for m in self.memberships if m.team.is_active]
        extra = [*self.grants, *(g for t in teams for g in t.grants)]
        return permissions_for(self.role_names) | {g.permission for g in extra if g.is_live}

    @property
    def may_sign_in(self) -> bool:
        over = self.access_ends_on and self.access_ends_on < utcnow().date()
        return self.is_active and not over


class Team(Base, Stamped):
    """People who work together. Work and access can be given to all of them."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Sees and plans the work of the members.
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Modules whose unassigned work comes to this team by itself.
    takes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    #: Give the team's unassigned work to whoever fits best and has room.
    assigns_itself: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    grants: Mapped[list["AccessGrant"]] = relationship(lazy="selectin", viewonly=True)


class TeamMember(Base):
    __tablename__ = "team_members"

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_by: Mapped[str] = mapped_column(String(320), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    team: Mapped["Team"] = relationship(lazy="selectin")


class AccessGrant(Base, Stamped):
    """One permission beyond the roles, for a person or a team, usually for a time."""

    __tablename__ = "access_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), nullable=True, index=True
    )
    permission: Mapped[str] = mapped_column(String(100), nullable=False)
    stage: Mapped[GrantStage] = mapped_column(
        str_enum(GrantStage), nullable=False, default=GrantStage.ACTIVE, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    asked_by: Mapped[str] = mapped_column(String(320), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def is_live(self) -> bool:
        over = self.ends_on and self.ends_on < utcnow().date()
        return self.stage == GrantStage.ACTIVE and not over

    __table_args__ = (
        CheckConstraint("(user_id IS NULL) <> (team_id IS NULL)", name="ck_grant_one_holder"),
    )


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
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AccountLink(Base):
    """A one-time secret sent to somebody, or the pause between the two sign-in steps.

    Only its hash is stored, so reading this table opens nothing.
    """

    __tablename__ = "account_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: invite, verify, reset or second_step
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    #: For an invitation: the name, roles and teams that come with it.
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    #: Used, replaced or taken back.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SignUp(Base, Stamped):
    """Somebody asking for an account. It opens nothing until a person agrees."""

    __tablename__ = "sign_ups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: unconfirmed, waiting, accepted or refused
    state: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    decided_by: Mapped[str | None] = mapped_column(String(320), nullable=True)


class RecoveryCode(Base):
    """Opens the second step once when the phone is gone."""

    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AccessEvent(Base):
    """One use of the public account pages: signing in, asking for a link, and so on."""

    __tablename__ = "access_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    address: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    device: Mapped[str | None] = mapped_column(String(300), nullable=True)


class SecurityPolicy(Base, Stamped):
    """The company's sign-in rules. One row, made when first changed."""

    __tablename__ = "security_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Whether people may ask for an account by themselves.
    sign_up: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Only these address endings may ask. Empty means any.
    domains: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    #: nobody, approvers (whoever approves or administers) or everyone
    second_step: Mapped[str] = mapped_column(String(20), nullable=False, default="nobody")
    session_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    idle_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    updated_by: Mapped[str | None] = mapped_column(String(320), nullable=True)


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
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("prototype_projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: The milestone it is a step of. Not the milestone's own reminder.
    milestone_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_milestones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("work_items.id", ondelete="CASCADE"), nullable=True, index=True
    )
    #: Must agree before it counts as finished.
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimate_hours: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    labels: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    #: Seen only by the people on it.
    is_private: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: Why the platform chose this person. Empty when a person chose.
    assigned_because: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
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
