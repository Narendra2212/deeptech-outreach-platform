"""Dispatch worker for reserved outreach sends.

The only component that actually delivers mail. It is separate from the API by
design: an HTTP request reserves a send, and this worker performs it, so no API
call — and no test — can put a message in front of an investor.

Ordering is the safety property
-------------------------------
A ledger row exists in ``RESERVED`` state *before* any provider call. The worker
claims it by moving it to ``DISPATCHING`` and **commits**, calls Gmail, then
records the outcome and commits again.

The first commit is what makes this safe. Only ``RESERVED`` rows are picked up,
so a worker that dies after Gmail accepted a message must not leave the row
looking reserved -- and an uncommitted change does exactly that when the
transaction rolls back. The claim is a conditional UPDATE, so two overlapping
workers cannot both win it.

Three outcomes, kept distinct:

* **SENT** — Gmail returned a message id.
* **FAILED_PRE_DISPATCH** — nothing was sent; safe to re-draft.
* **AMBIGUOUS** — the outcome is unknown. The row stays, the recipient is never
  retried, and a human resolves it. Collapsing this into "failed" is precisely
  how a founder emails the same investor twice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from src.config.constants import DispatchStatus
from src.config.settings import get_settings
from src.database.models import InvestorPerson, OutreachMessage, SendLedger
from src.integrations.gmail.client import (
    GmailAuthError,
    GmailSendError,
    GmailTransientError,
    SendReceipt,
)
from src.investors.models import DataRoomFile, FileAccess
from src.outreach.models import (
    AREA_OF,
    Campaign,
    CampaignRecipient,
    CampaignState,
    SendingMode,
)
from src.outreach.policy import modes
from src.outreach.replies import unsubscribe_link
from src.outreach.sending import DRAFT_PROVIDER, SendControls, message_content_hash
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["DispatchOutcome", "DispatchReport", "MailSender", "OutreachDispatcher"]


class MailSender(Protocol):
    """The provider surface the dispatcher needs.

    Matches :class:`~src.integrations.gmail.client.GmailClient` so the real
    client satisfies it, and so another provider can be substituted without
    touching dispatch logic.
    """

    async def send(
        self,
        *,
        recipient: str,
        subject: str,
        body_text: str,
        reply_to: str | None = None,
        **extras: Any,
    ) -> SendReceipt: ...


@dataclass(frozen=True)
class DispatchOutcome:
    """What happened to one reserved send."""

    ledger_id: int
    status: DispatchStatus
    provider_message_id: str | None = None
    error: str | None = None
    #: Exception class name, where one was raised. Recorded separately from the
    #: message because the run loop branches on the *kind* of failure, and
    #: matching against a human-readable message is unreliable.
    error_type: str | None = None

    @property
    def needs_human_review(self) -> bool:
        return self.status == DispatchStatus.AMBIGUOUS

    @property
    def is_credentials_failure(self) -> bool:
        """Whether this failed because the provider rejected our credentials."""
        return self.error_type == GmailAuthError.__name__


@dataclass(frozen=True)
class DispatchReport:
    """Summary of one dispatch run."""

    outcomes: tuple[DispatchOutcome, ...] = ()

    @property
    def sent(self) -> int:
        return sum(1 for o in self.outcomes if o.status == DispatchStatus.SENT)

    @property
    def failed(self) -> int:
        return sum(1 for o in self.outcomes if o.status == DispatchStatus.FAILED_PRE_DISPATCH)

    @property
    def ambiguous(self) -> tuple[DispatchOutcome, ...]:
        """Sends needing a human to confirm whether they arrived."""
        return tuple(o for o in self.outcomes if o.needs_human_review)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _topic(subject: str) -> str:
    return re.sub(r"^(re:\s*)+", "", subject.strip().lower())


class OutreachDispatcher:
    """Delivers reserved sends through a mail provider."""

    def __init__(self, session: AsyncSession, sender: MailSender):
        self.session = session
        self.sender = sender
        self.controls = SendControls(session)

    async def pending(self, *, limit: int = 50) -> Sequence[SendLedger]:
        """Ledger rows awaiting dispatch, oldest reservation first.

        Only ``RESERVED`` rows are returned. A ``DISPATCHING`` row is either
        in flight or was interrupted, and in neither case may it be picked up
        again automatically.
        """
        mode = await modes(self.session)
        sending = [area for area, m in mode.items() if m != SendingMode.DRAFT_ONLY]
        on_its_own = [
            audience for audience, area in AREA_OF.items() if mode[area] == SendingMode.CONTROLLED
        ]
        result = await self.session.execute(
            select(SendLedger)
            .where(
                SendLedger.dispatch_status == DispatchStatus.RESERVED,
                # A person sends these from their own Drafts folder.
                SendLedger.provider != DRAFT_PROVIDER,
                # Pausing a campaign holds what it has already queued.
                SendLedger.message_id.not_in(
                    select(OutreachMessage.id)
                    .join(
                        CampaignRecipient,
                        CampaignRecipient.id == OutreachMessage.campaign_recipient_id,
                    )
                    .join(Campaign, Campaign.id == CampaignRecipient.campaign_id)
                    .where(
                        (Campaign.state != CampaignState.ACTIVE)
                        | (Campaign.auto_enrol & Campaign.audience.not_in(on_its_own))
                    )
                ),
                SendLedger.message_id.in_(
                    select(OutreachMessage.id).where(
                        case(
                            (OutreachMessage.sales_contact_id.is_not(None), "sales"),
                            else_="fundraising",
                        ).in_(sending)
                    )
                ),
            )
            .order_by(SendLedger.reserved_at)
            .limit(limit)
        )
        return result.scalars().all()

    async def dispatch_one(self, entry: SendLedger) -> DispatchOutcome:
        """Dispatch a single reserved send.

        Re-checks the approval hash immediately before sending. The reservation
        already verified it, but this is the last point before the message
        becomes irreversible, and the cost of the extra check is one comparison.
        """
        if entry.dispatch_status != DispatchStatus.RESERVED:
            raise ValueError(f"Ledger {entry.id} is {entry.dispatch_status}, not reserved")

        message = await self.session.get(OutreachMessage, entry.message_id)
        if message is None:
            await self.controls.mark_failed(
                entry,
                error_code="message_missing",
                error_detail="The message row no longer exists",
            )
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error="message_missing",
            )

        if message_content_hash(message) != entry.approval_sha256:
            # Content changed after reservation. Nothing has been sent, so this
            # is a clean failure rather than an ambiguous one.
            await self.controls.mark_failed(
                entry,
                error_code="content_changed",
                error_detail=(
                    "Message content no longer matches the approved hash; it "
                    "must be re-approved as it now reads"
                ),
            )
            logger.warning(
                "Dispatch refused: content changed after approval",
                ledger_id=entry.id,
                message_id=message.id,
            )
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error="content_changed",
            )

        files, problem = await self._attachments(message)
        if problem:
            await self.controls.mark_failed(entry, error_code="attachment", error_detail=problem)
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error="attachment",
            )

        # Someone may have opted out between reservation and now.
        person = (
            await self.session.get(InvestorPerson, message.recipient_person_id)
            if message.recipient_person_id
            else None
        )
        suppression = await self.controls.suppression_for(
            recipient_normalized=entry.recipient_normalized, person=person
        )
        if suppression is not None:
            await self.controls.mark_failed(
                entry, error_code="suppressed", error_detail=suppression.reason
            )
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error="suppressed",
            )

        claimed = await self.session.execute(
            update(SendLedger)
            .where(
                SendLedger.id == entry.id,
                SendLedger.dispatch_status == DispatchStatus.RESERVED,
            )
            .values(dispatch_status=DispatchStatus.DISPATCHING, dispatch_started_at=_utcnow())
            .execution_options(synchronize_session=False)
        )
        await self.session.commit()
        await self.session.refresh(entry)
        if claimed.rowcount != 1:
            logger.info("Send already claimed by another worker", ledger_id=entry.id)
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.DISPATCHING,
                error="claimed_elsewhere",
            )

        extras = await self._extras(message, entry)
        if files:
            extras["attachments"] = files
        try:
            receipt = await self.sender.send(
                recipient=message.recipient_address,
                subject=message.subject,
                body_text=message.body_text,
                **extras,
            )
        except GmailTransientError as exc:
            # Unknown outcome. The row stays so the recipient is never retried.
            await self.controls.mark_ambiguous(entry, error_detail=str(exc))
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.AMBIGUOUS,
                error=str(exc),
            )
        except GmailAuthError as exc:
            # Refused at the door, so nothing was sent. Keep the place in the
            # queue: it goes out once the connection is repaired.
            entry.dispatch_status = DispatchStatus.RESERVED
            entry.dispatch_started_at = None
            entry.error_code, entry.error_detail = type(exc).__name__, str(exc)
            await self.session.flush()
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error=str(exc),
                error_type=type(exc).__name__,
            )
        except GmailSendError as exc:
            await self.controls.mark_failed(
                entry, error_code=type(exc).__name__, error_detail=str(exc)
            )
            return DispatchOutcome(
                ledger_id=entry.id,
                status=DispatchStatus.FAILED_PRE_DISPATCH,
                error=str(exc),
                error_type=type(exc).__name__,
            )
        except Exception as exc:
            # An unexpected error after DISPATCHING cannot be assumed harmless.
            await self.controls.mark_ambiguous(entry, error_detail=f"Unexpected error: {exc}")
            logger.error(
                "Unexpected dispatch error; recorded as ambiguous",
                ledger_id=entry.id,
                error=str(exc),
            )
            return DispatchOutcome(
                ledger_id=entry.id, status=DispatchStatus.AMBIGUOUS, error=str(exc)
            )

        await self.controls.mark_dispatched(
            entry,
            provider_message_id=receipt.provider_message_id,
            thread_id=receipt.thread_id,
            rfc_message_id=receipt.rfc_message_id,
        )
        return DispatchOutcome(
            ledger_id=entry.id,
            status=DispatchStatus.SENT,
            provider_message_id=receipt.provider_message_id,
        )

    async def _attachments(
        self, message: OutreachMessage
    ) -> tuple[list[tuple[str, bytes]], str | None]:
        """The approved files, if each is still cleared for investors and unchanged."""
        files = []
        for wanted in (message.attachments or {}).get("files", []):
            item = await self.session.get(
                DataRoomFile, wanted["id"], options=[undefer(DataRoomFile.content)]
            )
            if (
                item is None
                or item.withdrawn_at
                or item.access != FileAccess.INVESTORS
                or item.sha256 != wanted["sha256"]
            ):
                return [], f"{wanted['name']} is no longer cleared for investors"
            files.append((wanted["name"], item.content))
        return files, None

    async def _extras(self, message: OutreachMessage, entry: SendLedger) -> dict[str, Any]:
        """Headers that depend on earlier mail: the conversation, and opting out."""
        extras: dict[str, Any] = {}
        if link := unsubscribe_link(entry.recipient_normalized, get_settings()):
            extras["unsubscribe_url"] = link
        if message.subject.lower().startswith("re:"):
            previous = (
                await self.session.execute(
                    select(SendLedger, OutreachMessage.subject)
                    .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
                    .where(
                        SendLedger.recipient_normalized == entry.recipient_normalized,
                        SendLedger.dispatch_status == DispatchStatus.SENT,
                        SendLedger.thread_id.is_not(None),
                    )
                    .order_by(SendLedger.sequence_step.desc())
                    .limit(1)
                )
            ).first()
            if previous and _topic(previous.subject) == _topic(message.subject):
                extras["thread_id"] = previous.SendLedger.thread_id
                if previous.SendLedger.rfc_message_id:
                    extras["references"] = previous.SendLedger.rfc_message_id
        return extras

    async def run(self, *, limit: int = 50) -> DispatchReport:
        """Dispatch every pending send.

        Stops early on an authentication failure: if credentials are rejected,
        every remaining send would fail the same way, and marking them all
        failed would discard reservations that are still valid.
        """
        outcomes: list[DispatchOutcome] = []

        for entry in await self.pending(limit=limit):
            outcome = await self.dispatch_one(entry)
            await self.session.commit()
            outcomes.append(outcome)

            if outcome.is_credentials_failure:
                logger.error(
                    "Halting dispatch run: credentials rejected",
                    remaining_reservations_preserved=True,
                )
                break

        report = DispatchReport(outcomes=tuple(outcomes))
        logger.info(
            "Dispatch run complete",
            sent=report.sent,
            failed=report.failed,
            ambiguous=len(report.ambiguous),
        )
        return report
