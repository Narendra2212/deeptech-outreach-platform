"""Human approval, bound to exactly what was approved.

The same idea as outreach approvals, generalised: a request carries a SHA-256 of
its subject, and :meth:`ApprovalService.consume` refuses to run the action if
the subject no longer hashes to that value. Approving a purchase order for ten
motors does not approve the same order edited to a hundred.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import json_safe, record
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalDecision, ApprovalPolicy, ApprovalRequest
from src.core.work import notify_permission, notify_user_named
from src.database.types import utcnow

#: Every action that can need approval. Policies may be set for these only.
KNOWN_ACTIONS = (
    "campaign.start",
    "content.publish",
    "data_room.share",
    "document.sign",
    "grant.submit",
    "milestone.complete",
    "sales_document.issue",
    "sending.autonomy",
    "spending.bill",
    "spending.budget",
    "spending.purchase",
    "tax.paper.close",
    "erp.bom.submit",
    "erp.delivery_note.submit",
    "erp.journal_entry.submit",
    "erp.payment_entry.submit",
    "erp.purchase_invoice.submit",
    "erp.purchase_order.submit",
    "erp.purchase_receipt.submit",
    "erp.quality_inspection.submit",
    "erp.sales_invoice.submit",
    "erp.sales_order.submit",
    "erp.stock_entry.submit",
    "erp.work_order.submit",
)


class ApprovalError(RuntimeError):
    """The action lacks the authority it needs."""


def fingerprint(content: Any) -> str:
    payload = json.dumps(json_safe(content), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class ApprovalService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def policy_for(self, action: str, amount: Decimal | None) -> ApprovalPolicy | None:
        """The configured policy with the highest threshold this amount reaches.

        An action whose amount is unknown gets the *strictest* tier. Falling
        back to the cheapest one would make omitting the amount a way round it.
        """
        query = select(ApprovalPolicy).where(ApprovalPolicy.action == action)
        if amount is not None:
            query = query.where(ApprovalPolicy.min_amount <= amount)
        return await self.session.scalar(query.order_by(ApprovalPolicy.min_amount.desc()).limit(1))

    async def request(
        self,
        *,
        action: str,
        permission: str,
        subject_type: str,
        subject_id: Any,
        content: Any,
        summary: str,
        by: Principal,
        amount: Decimal | None = None,
        currency: str | None = None,
    ) -> ApprovalRequest:
        """Raise a request, or return the open one for identical content.

        An open request for *different* content is superseded.
        """
        digest = fingerprint(content)
        open_requests = await self.session.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.action == action,
                ApprovalRequest.subject_type == subject_type,
                ApprovalRequest.subject_id == str(subject_id),
                ApprovalRequest.state.in_([ApprovalState.PENDING, ApprovalState.APPROVED]),
            )
        )
        for existing in open_requests:
            if existing.content_sha256 == digest:
                return existing
            existing.state = ApprovalState.SUPERSEDED
            existing.resolved_at = utcnow()

        policy = await self.policy_for(action, amount)
        request = ApprovalRequest(
            action=action,
            permission=permission,
            subject_type=subject_type,
            subject_id=str(subject_id),
            content_sha256=digest,
            summary=summary,
            amount=amount,
            currency=currency,
            requested_by=by.name,
            approvals_required=policy.approvals_required if policy else 1,
            allow_self_approval=policy.allow_self_approval if policy else False,
            decisions=[],
        )
        self.session.add(request)
        await self.session.flush()
        record(
            self.session,
            by,
            "approval.requested",
            subject_type,
            subject_id,
            {"request": {"to": request.id}, "action": {"to": action}, "amount": {"to": amount}},
        )
        await notify_permission(
            self.session,
            permission,
            kind="approval",
            message=f"Approval needed: {summary}",
            link="#/inbox",
            dedupe_key=f"approval:{request.id}",
            exclude=None if request.allow_self_approval else by.name,
        )
        return request

    async def withdraw(self, *, action: str, subject_type: str, subject_id: Any) -> None:
        """Close what is still waiting, because its subject changed or was dropped."""
        for request in await self.session.scalars(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.action == action,
                ApprovalRequest.subject_type == subject_type,
                ApprovalRequest.subject_id == str(subject_id),
                ApprovalRequest.state.in_([ApprovalState.PENDING, ApprovalState.APPROVED]),
            )
            .with_for_update()
        ):
            request.state = ApprovalState.SUPERSEDED
            request.resolved_at = utcnow()

    async def decide(
        self, request_id: int, *, approve: bool, by: Principal, reason: str | None = None
    ) -> ApprovalRequest:
        request = await self.session.scalar(
            select(ApprovalRequest).where(ApprovalRequest.id == request_id).with_for_update()
        )
        if request is None:
            raise LookupError(f"No approval request {request_id}")
        by.require(request.permission)
        if not by.verified:
            # A shared key could otherwise approve what its holder asked for.
            raise ApprovalError("Approving needs a personal account; sign in as yourself")
        if request.state != ApprovalState.PENDING:
            raise ApprovalError(f"This request is already {request.state.value}")
        if approve and by.name == request.requested_by and not request.allow_self_approval:
            raise ApprovalError(
                "The person who asked cannot also approve. Another approver is needed, or "
                "an approval policy that allows self-approval for this action."
            )
        if any(d.decided_by == by.name for d in request.decisions):
            raise ApprovalError("You have already decided on this request")
        if not approve and not (reason and reason.strip()):
            raise ApprovalError("A rejection needs a reason")

        request.decisions.append(
            ApprovalDecision(decided_by=by.name, approved=approve, reason=reason)
        )
        if not approve:
            request.state = ApprovalState.REJECTED
        elif sum(d.approved for d in request.decisions) >= request.approvals_required:
            request.state = ApprovalState.APPROVED
        if request.state != ApprovalState.PENDING:
            request.resolved_at = utcnow()
            await notify_user_named(
                self.session,
                request.requested_by,
                kind="approval",
                message=f"{request.state.value.capitalize()}: {request.summary}",
                link="#/inbox",
                dedupe_key=f"approval:{request.id}:{request.state.value}",
            )
        await self.session.flush()
        record(
            self.session,
            by,
            "approval.approved" if approve else "approval.rejected",
            request.subject_type,
            request.subject_id,
            {"request": {"to": request.id}},
            reason,
        )
        return request

    async def consume(
        self, *, action: str, subject_type: str, subject_id: Any, content: Any
    ) -> ApprovalRequest:
        """Spend the approval for this exact content, or refuse.

        Call in the same transaction as the action. The row lock means two
        concurrent attempts cannot both spend it.
        """
        request = await self.session.scalar(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.action == action,
                ApprovalRequest.subject_type == subject_type,
                ApprovalRequest.subject_id == str(subject_id),
                ApprovalRequest.state == ApprovalState.APPROVED,
            )
            .order_by(ApprovalRequest.id.desc())
            .limit(1)
            .with_for_update()
        )
        if request is None:
            raise ApprovalError("This has not been approved")
        if request.content_sha256 != fingerprint(content):
            raise ApprovalError("It changed after it was approved, so it needs approving again")
        request.state = ApprovalState.EXECUTED
        await self.session.flush()
        return request
