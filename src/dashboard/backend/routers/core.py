"""Sign-in, user administration, approvals, tasks and notifications."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select, update

from src.core.approvals import KNOWN_ACTIONS, ApprovalError, ApprovalService
from src.core.audit import apply_changes, record
from src.core.enums import ApprovalState, WorkPriority, WorkState
from src.core.identity import IdentityError, IdentityService, Principal, principal_for
from src.core.models import (
    ApprovalPolicy,
    ApprovalRequest,
    AuditEvent,
    Notification,
    User,
    WorkItem,
)
from src.core.permissions import ALL_PERMISSIONS, ROLES
from src.core.work import CLOSED, WorkError, create_task, update_task
from src.dashboard.backend.deps import Caller, Session
from src.database.types import utcnow

router = APIRouter(prefix="/api", tags=["platform"])


# -- sign-in -----------------------------------------------------------------


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1000)


class PasswordIn(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


def _me(principal: Principal, user: User | None) -> dict[str, Any]:
    return {
        "name": principal.name,
        "full_name": user.full_name if user else None,
        "user_id": principal.user_id,
        "verified": principal.verified,
        "roles": user.role_names if user else [],
        "permissions": sorted(principal.permissions),
    }


@router.post("/auth/login")
async def login(payload: LoginIn, session: Session):
    result = await IdentityService(session).sign_in(payload.email, payload.password)
    # Committed either way: a failed attempt has to be counted.
    await session.commit()
    if result is None:
        raise HTTPException(
            status_code=401,
            detail="Sign-in failed. After five wrong passwords an account locks for 15 minutes.",
        )
    token, user = result
    return {"token": token, "user": _me(principal_for(user), user)}


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, session: Session, caller: Caller) -> None:
    _, _, token = request.headers.get("Authorization", "").partition(" ")
    if token:
        await IdentityService(session).sign_out(token)
        await session.commit()


@router.get("/auth/me")
async def me(session: Session, caller: Caller):
    user = await session.get(User, caller.user_id) if caller.user_id else None
    return _me(caller, user)


@router.post("/auth/password", status_code=204)
async def change_password(payload: PasswordIn, session: Session, caller: Caller) -> None:
    if caller.user_id is None:
        raise HTTPException(status_code=409, detail="The shared key has no password")
    user = await session.get(User, caller.user_id)
    try:
        await IdentityService(session).change_password(
            user, current=payload.current, new=payload.new, by=caller
        )
    except IdentityError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()


# -- administration ----------------------------------------------------------


class UserIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(max_length=1000)
    roles: list[str] = Field(min_length=1)


class UserPatch(BaseModel):
    roles: list[str] | None = Field(default=None, min_length=1)
    is_active: bool | None = None


class PolicyIn(BaseModel):
    action: str = Field(min_length=1, max_length=100)
    min_amount: Decimal = Field(default=Decimal(0), ge=0)
    approvals_required: int = Field(default=1, ge=1, le=5)
    allow_self_approval: bool = False


def _user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "roles": user.role_names,
        "last_login_at": user.last_login_at,
    }


@router.get("/admin/users")
async def list_users(session: Session):
    users = (await session.scalars(select(User).order_by(User.email))).all()
    return {"items": [_user(u) for u in users], "roles": sorted(ROLES)}


@router.get("/people")
async def list_people(session: Session):
    """Names only, for assigning work. Anyone signed in may see colleagues."""
    users = await session.scalars(
        select(User).where(User.is_active.is_(True)).order_by(User.full_name)
    )
    return {"items": [{"id": u.id, "full_name": u.full_name} for u in users]}


@router.post("/admin/users", status_code=201)
async def create_user(payload: UserIn, session: Session, caller: Caller):
    try:
        user = await IdentityService(session).create_user(**payload.model_dump(), by=caller)
    except IdentityError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return _user(user)


@router.patch("/admin/users/{user_id}")
async def change_user(user_id: int, payload: UserPatch, session: Session, caller: Caller):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail=f"No user {user_id}")
    service = IdentityService(session)
    try:
        if payload.roles is not None:
            await service.set_roles(user, payload.roles, by=caller)
        if payload.is_active is not None:
            await service.set_active(user, payload.is_active, by=caller)
    except IdentityError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return _user(user)


def _policy(policy: ApprovalPolicy) -> dict[str, Any]:
    return {
        "id": policy.id,
        "action": policy.action,
        "min_amount": str(policy.min_amount),
        "approvals_required": policy.approvals_required,
        "allow_self_approval": policy.allow_self_approval,
        "updated_by": policy.updated_by,
    }


@router.get("/admin/policies")
async def list_policies(session: Session):
    policies = await session.scalars(
        select(ApprovalPolicy).order_by(ApprovalPolicy.action, ApprovalPolicy.min_amount)
    )
    return {
        "items": [_policy(p) for p in policies],
        "actions": KNOWN_ACTIONS,
        "default": "One approver, who may not be the person asking.",
    }


@router.put("/admin/policies")
async def set_policy(payload: PolicyIn, session: Session, caller: Caller):
    """Set the policy for an action at a threshold.

    Restricted to someone who already holds every permission. Loosening who may
    approve a payment is itself a decision about payments, so an administrator
    alone cannot do it.
    """
    if not caller.verified or caller.permissions != ALL_PERMISSIONS:
        raise HTTPException(status_code=403, detail="Only a founder can change approval policy")
    if payload.action not in KNOWN_ACTIONS:
        raise HTTPException(status_code=422, detail=f"No such action: {payload.action}")
    policy = await session.scalar(
        select(ApprovalPolicy).where(
            ApprovalPolicy.action == payload.action,
            ApprovalPolicy.min_amount == payload.min_amount,
        )
    )
    if policy is None:
        policy = ApprovalPolicy(
            action=payload.action, min_amount=payload.min_amount, updated_by=caller.name
        )
        session.add(policy)
    changes = apply_changes(
        policy,
        {
            "approvals_required": payload.approvals_required,
            "allow_self_approval": payload.allow_self_approval,
            "updated_by": caller.name,
        },
    )
    await session.flush()
    record(session, caller, "policy.set", "approval_policy", policy.id, changes)
    await session.commit()
    return _policy(policy)


@router.get("/admin/audit")
async def audit_log(
    session: Session,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    query = select(AuditEvent)
    for column, value in (
        (AuditEvent.entity_type, entity_type),
        (AuditEvent.entity_id, entity_id),
        (AuditEvent.actor, actor),
    ):
        if value:
            query = query.where(column == value)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    events = await session.scalars(query.order_by(AuditEvent.id.desc()).limit(limit).offset(offset))
    return {
        "total": total,
        "items": [
            {
                "id": e.id,
                "occurred_at": e.occurred_at,
                "actor": e.actor,
                "actor_verified": e.actor_verified,
                "action": e.action,
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "changes": e.changes,
                "reason": e.reason,
            }
            for e in events
        ],
    }


# -- approvals ---------------------------------------------------------------


class DecisionIn(BaseModel):
    approve: bool
    reason: str | None = Field(default=None, max_length=2000)


def approval_out(request: ApprovalRequest, caller: Principal) -> dict[str, Any]:
    return {
        "id": request.id,
        "action": request.action,
        "subject_type": request.subject_type,
        "subject_id": request.subject_id,
        "summary": request.summary,
        "amount": None if request.amount is None else str(request.amount),
        "currency": request.currency,
        "state": request.state,
        "requested_by": request.requested_by,
        "requested_at": request.created_at,
        "approvals_required": request.approvals_required,
        "decisions": [
            {
                "decided_by": d.decided_by,
                "approved": d.approved,
                "reason": d.reason,
                "decided_at": d.decided_at,
            }
            for d in request.decisions
        ],
        "can_decide": (
            request.state == ApprovalState.PENDING
            and caller.verified
            and caller.can(request.permission)
            and (request.allow_self_approval or request.requested_by != caller.name)
            and all(d.decided_by != caller.name for d in request.decisions)
        ),
    }


@router.get("/approvals")
async def list_approvals(
    session: Session, caller: Caller, state: ApprovalState | None = ApprovalState.PENDING
):
    """Requests the caller may decide, or raised themselves."""
    query = select(ApprovalRequest).where(
        or_(
            ApprovalRequest.permission.in_(caller.permissions),
            ApprovalRequest.requested_by == caller.name,
        )
    )
    if state:
        query = query.where(ApprovalRequest.state == state)
    requests = await session.scalars(query.order_by(ApprovalRequest.id.desc()).limit(200))
    return {"items": [approval_out(r, caller) for r in requests]}


@router.post("/approvals/{request_id}/decision")
async def decide(request_id: int, payload: DecisionIn, session: Session, caller: Caller):
    try:
        request = await ApprovalService(session).decide(
            request_id, approve=payload.approve, by=caller, reason=payload.reason
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    return approval_out(request, caller)


# -- tasks -------------------------------------------------------------------


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    priority: WorkPriority = WorkPriority.MEDIUM
    assignee_id: int | None = None
    due_at: datetime | None = None
    acceptance_criteria: str | None = None
    subject_type: str | None = Field(default=None, max_length=80)
    subject_id: str | None = Field(default=None, max_length=140)

    @field_validator("due_at")
    @classmethod
    def _naive_utc(cls, value: datetime | None) -> datetime | None:
        """Columns hold naive UTC; convert anything that arrives with an offset."""
        if value is not None and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value


class TaskPatch(TaskIn):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    priority: WorkPriority | None = None
    state: WorkState | None = None
    completion_evidence: str | None = None


def task_out(item: WorkItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "title": item.title,
        "description": item.description,
        "kind": item.kind,
        "state": item.state,
        "priority": item.priority,
        "assignee_id": item.assignee_id,
        "due_at": item.due_at,
        "is_overdue": bool(item.due_at and item.due_at < utcnow() and item.state not in CLOSED),
        "subject_type": item.subject_type,
        "subject_id": item.subject_id,
        "acceptance_criteria": item.acceptance_criteria,
        "completion_evidence": item.completion_evidence,
        "created_by": item.created_by,
    }


def _own_tasks(caller: Principal):
    """Tasks a caller may see: their own, ones they raised, ones nobody has.

    A founder sees all of them. Unassigned work is for people who can do some,
    not for outside professionals and others who only read.
    """
    if caller.permissions == ALL_PERMISSIONS:
        return select(WorkItem)
    if not any(p.endswith(".write") for p in caller.permissions):
        return select(WorkItem).where(
            or_(WorkItem.assignee_id == caller.user_id, WorkItem.created_by == caller.name)
        )
    return select(WorkItem).where(
        or_(
            WorkItem.assignee_id == caller.user_id,
            WorkItem.created_by == caller.name,
            WorkItem.assignee_id.is_(None),
        )
    )


@router.get("/tasks")
async def list_tasks(
    session: Session,
    caller: Caller,
    mine: bool = False,
    include_closed: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    query = _own_tasks(caller)
    if mine:
        query = query.where(WorkItem.assignee_id == caller.user_id)
    if not include_closed:
        query = query.where(WorkItem.state.not_in(CLOSED))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    items = await session.scalars(
        query.order_by(WorkItem.due_at.asc().nulls_last(), WorkItem.id).limit(limit).offset(offset)
    )
    return {"total": total, "items": [task_out(i) for i in items]}


async def _check_assignee(session, values: dict[str, Any]) -> None:
    assignee = values.get("assignee_id")
    if assignee is not None and await session.get(User, assignee) is None:
        raise HTTPException(status_code=422, detail=f"No user {assignee}")


@router.post("/tasks", status_code=201)
async def add_task(payload: TaskIn, session: Session, caller: Caller):
    values = payload.model_dump()
    await _check_assignee(session, values)
    item = await create_task(session, by=caller, **values)
    await session.commit()
    return task_out(item)


@router.patch("/tasks/{task_id}")
async def change_task(task_id: int, payload: TaskPatch, session: Session, caller: Caller):
    item = await session.scalar(_own_tasks(caller).where(WorkItem.id == task_id))
    if item is None:
        raise HTTPException(status_code=404, detail=f"No task {task_id}")
    values = payload.model_dump(exclude_unset=True)
    await _check_assignee(session, values)
    try:
        await update_task(session, item, values, by=caller)
    except WorkError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    return task_out(item)


# -- notifications -----------------------------------------------------------


@router.get("/notifications")
async def list_notifications(session: Session, caller: Caller, unread: bool = True):
    query = select(Notification).where(Notification.user_id == caller.user_id)
    if unread:
        query = query.where(Notification.read_at.is_(None))
    notices = await session.scalars(query.order_by(Notification.id.desc()).limit(100))
    return {
        "items": [
            {
                "id": n.id,
                "kind": n.kind,
                "message": n.message,
                "link": n.link,
                "created_at": n.created_at,
                "read_at": n.read_at,
            }
            for n in notices
        ]
    }


@router.post("/notifications/read", status_code=204)
async def mark_read(session: Session, caller: Caller) -> None:
    await session.execute(
        update(Notification)
        .where(Notification.user_id == caller.user_id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    await session.commit()


__all__ = ["approval_out", "router", "task_out"]
