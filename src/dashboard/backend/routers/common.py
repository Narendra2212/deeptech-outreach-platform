"""What the company-operations routers share: refusals, inputs, output and files."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, create_model
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from src.ai_engine.agents.base import AgentRefusalError
from src.ai_engine.agents.providers import ModelCallError, ModelNotConfiguredError
from src.automation.errors import AutomationError
from src.banking.feeds import FeedError
from src.banking.service import BankError
from src.banking.statements import StatementError
from src.company.profile import ProfileError
from src.compliance.service import MAX_FILE, ComplianceError
from src.core.approvals import ApprovalError
from src.core.audit import json_safe
from src.core.identity import IdentityError
from src.core.models import ApprovalRequest, User
from src.core.work import WorkError
from src.crm.directory import DirectoryError
from src.database.models import SendLedger
from src.documents.service import DocumentError
from src.funding.work import FundingError
from src.grants.applications import GrantError
from src.integrations.gmail import GmailAuthError, GmailTransientError
from src.investors.desk import InvalidTransitionError, InvestorError
from src.marketing.service import ContentError
from src.outreach.sending import DRAFT_PROVIDER, OutreachGuardError
from src.prepared.service import PaperError
from src.projects.service import ProjectError
from src.reports.service import ReportError
from src.sales.enums import Confidence
from src.sales.errors import SalesError
from src.spending.service import SpendingError
from src.tax.rules import TaxError
from src.utils.reading import ReadingError
from src.utils.site import SiteError
from src.workflows.service import WorkflowError

#: Rules that said no. Their own words are shown to the user.
REFUSALS = (
    AgentRefusalError,
    AutomationError,
    DirectoryError,
    SalesError,
    ComplianceError,
    ContentError,
    DocumentError,
    PaperError,
    ProjectError,
    SpendingError,
    BankError,
    FeedError,
    StatementError,
    TaxError,
    WorkflowError,
    ApprovalError,
    IdentityError,
    WorkError,
    OutreachGuardError,
    InvestorError,
    InvalidTransitionError,
    GrantError,
    FundingError,
    ProfileError,
    ReportError,
    ReadingError,
    SiteError,
    GmailAuthError,
    GmailTransientError,
    ModelNotConfiguredError,
    ModelCallError,
)


class refusals:  # noqa: N801 - reads as a statement at the call site
    """Turn domain refusals into HTTP errors with their own words."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, kind, exc, tb):
        if isinstance(exc, LookupError):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if isinstance(exc, REFUSALS):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if isinstance(exc, StaleDataError):
            raise HTTPException(
                status_code=409, detail="Someone else changed this. Reload and try again."
            ) from exc
        if isinstance(exc, IntegrityError):
            raise HTTPException(
                status_code=409, detail="That conflicts with an existing record"
            ) from exc
        return False


def out(item: Any, **extra: Any) -> dict[str, Any]:
    """A row's own columns. Decimals become strings, so no client rounds them."""
    return json_safe({c.key: getattr(item, c.key) for c in item.__table__.columns}) | extra


async def find(session, model, item_id: int):
    item = await session.get(model, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"No {model.__tablename__} {item_id}")
    return item


async def approval_of(session, kind: str, item_id: int) -> dict[str, Any] | None:
    """How the latest request about a record stands, and what was said."""
    request = await session.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.subject_type == kind, ApprovalRequest.subject_id == str(item_id))
        .order_by(ApprovalRequest.id.desc())
        .limit(1)
    )
    if request is None:
        return None
    said = [{"by": d.decided_by, "approved": d.approved, "reason": d.reason}
            for d in request.decisions]  # fmt: skip
    return {"state": request.state, "asked_by": request.requested_by, "decisions": said}


async def page(session, query, order, limit: int, offset: int) -> tuple[int, list]:
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(query.order_by(*order).limit(limit).offset(offset))
    return total, list(rows.unique())


Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]
Money = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]
Text = Annotated[str, Field(max_length=20_000)]
Short = Annotated[str, Field(min_length=1, max_length=300)]
Link = Annotated[str, Field(pattern=r"^https?://", max_length=1000)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class In(BaseModel):
    """Unknown fields are refused, so a misspelt one is not silently dropped."""

    model_config = ConfigDict(extra="forbid")


def _optional(info) -> Any:
    kind = info.annotation
    for constraint in info.metadata:
        kind = Annotated[kind, constraint]
    return kind | None


def patch_of(model: type[BaseModel], *without: str) -> type[BaseModel]:
    """The same fields, all optional. Only those sent are applied."""
    fields = {
        name: (_optional(info), None)
        for name, info in model.model_fields.items()
        if name not in without
    }
    return create_model(model.__name__.replace("In", "Patch"), __base__=In, **fields)


class SourceIn(In):
    source_url: Link | None = None
    evidence: Text | None = None
    last_verified_on: date | None = None
    confidence: Confidence = Confidence.UNVERIFIED


def sent(payload: BaseModel, *required: str) -> dict[str, Any]:
    """Fields the caller sent. Clearing a mandatory one is refused."""
    values = payload.model_dump(exclude_unset=True)
    for name, value in values.items():
        if value is None and name in required:
            raise HTTPException(status_code=422, detail=f"{name} cannot be empty")
    return values


async def sender_name(session, caller) -> str:
    user = await session.get(User, caller.user_id) if caller.user_id else None
    return user.full_name if user else "[your name]"


def search_provider():
    """The search services with a key, or a refusal when there is none."""
    from src.search_engines.manager import licensed_search

    manager = licensed_search()
    if manager is None:
        raise HTTPException(
            status_code=503,
            detail="No search provider is configured. Add a Google, Bing or SerpAPI key in "
            "Settings.",
        )
    return manager


async def messages_out(session, rows) -> list[dict[str, Any]]:
    """Messages, with how sending each one stands."""
    ledger = {
        entry.message_id: entry
        for entry in await session.scalars(
            select(SendLedger).where(SendLedger.message_id.in_([m.id for m in rows]))
        )
    }
    shown = []
    for message in rows:
        entry = ledger.get(message.id)
        shown.append(
            out(
                message,
                dispatch=entry.dispatch_status.value if entry else None,
                in_drafts=bool(entry) and entry.provider == DRAFT_PROVIDER,
                problem=entry.error_detail if entry else None,
            )
        )
    return shown


def mailbox():
    from src.integrations.gmail import GmailClient, GmailCredentials

    return GmailClient(GmailCredentials.from_settings())


async def read_upload(request: Request, filename: str) -> tuple[bytes, str]:
    """The request body as a file, and a bare name safe for headers and archives."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_FILE:
            raise HTTPException(status_code=413, detail="Files can be up to 15 MB")
    safe = re.sub(r"[^\w.\- ()]", "_", re.split(r"[/\\]", filename)[-1])[-150:].lstrip(".")
    return bytes(content), safe or "file"


def as_download(content: bytes, name: str) -> Response:
    """Always a download: an uploaded page must never run on this address."""
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
