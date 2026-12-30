"""SQLAlchemy Repository Adapters — the ONLY layer touching ORM models.

Swapping SQLAlchemy for pure SQL / dbmate later requires editing ONLY this file.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    ApprovalStatus,
    DispatchStatus,
    MessageState,
    SuppressionScope,
    SuppressionSource,
)
from src.database.models import (
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.database.types import utcnow
from src.outreach.models import (
    Audience,
    Campaign,
    CampaignRecipient,
    CampaignState,
    CampaignStep,
    RecipientState,
    SendingMode,
    SendingPolicy,
)
from src.platform.errors import ValidationError
from src.platform.modules.campaigns.adapters import (
    SqlAlchemyCrmDirectoryAdapter,
    SqlAlchemyInvestorDirectoryAdapter,
)
from src.platform.modules.campaigns.contracts import (
    ContactDirectoryPort,
    InvestorDirectoryPort,
)
from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    CampaignStepVO,
    DispatchJobEntity,
    EmailTrackingRecord,
    SendingPolicyEntity,
    SuppressionEntity,
    content_sha256,
)
from src.platform.outbox.models import CampaignDispatchJob
from src.platform.outbox.relay import OutboxWriter
from src.platform.utils.domain import normalize_domain, normalize_email
from src.platform.utils.excel_parser import ParsedRecipientRow, render_template_text


class SqlAlchemyCampaignRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: Campaign) -> CampaignEntity:
        return CampaignEntity(
            id=row.id,
            name=row.name,
            audience=row.audience.value,  # type: ignore[arg-type]
            sender_name=row.sender_name,
            created_by=row.created_by,
            state=row.state.value,  # type: ignore[arg-type]
            daily_limit=row.daily_limit,
            round_id=row.round_id,
            then_nurture=row.then_nurture,
            paused_reason=row.paused_reason,
            approved_by=row.approved_by,
            started_at=row.started_at,
            brief=row.brief,
            steps=[
                CampaignStepVO(
                    position=s.position,
                    wait_days=s.wait_days,
                    subject=s.subject,
                    body=s.body,
                )
                for s in sorted(row.steps, key=lambda x: x.position)
            ],
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list_campaigns(
        self,
        *,
        audiences: list[AudienceType],
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CampaignEntity], int]:
        if not audiences:
            return [], 0
        enum_audiences = [Audience(a) for a in audiences]
        total = (
            await self._session.scalar(
                select(func.count()).select_from(Campaign).where(Campaign.audience.in_(enum_audiences))
            )
            or 0
        )
        result = await self._session.scalars(
            select(Campaign)
            .where(Campaign.audience.in_(enum_audiences))
            .order_by(Campaign.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [self._to_entity(r) for r in result.all()], int(total)

    async def get_by_id(self, campaign_id: int) -> CampaignEntity | None:
        row = await self._session.get(Campaign, campaign_id)
        return self._to_entity(row) if row else None

    async def save(self, entity: CampaignEntity) -> CampaignEntity:
        if entity.id is None:
            row = Campaign(
                name=entity.name,
                audience=Audience(entity.audience),
                round_id=entity.round_id,
                state=CampaignState(entity.state),
                sender_name=entity.sender_name,
                daily_limit=entity.daily_limit,
                paused_reason=entity.paused_reason,
                created_by=entity.created_by,
                approved_by=entity.approved_by,
                started_at=entity.started_at,
                then_nurture=entity.then_nurture,
                brief=entity.brief,
                steps=[
                    CampaignStep(
                        position=s.position,
                        wait_days=s.wait_days,
                        subject=s.subject,
                        body=s.body,
                    )
                    for s in entity.steps
                ],
            )
            self._session.add(row)
        else:
            row = await self._session.get(Campaign, entity.id)
            if row is None:
                raise LookupError(f"Campaign {entity.id} missing on save")
            row.name = entity.name
            row.state = CampaignState(entity.state)
            row.sender_name = entity.sender_name
            row.daily_limit = entity.daily_limit
            row.paused_reason = entity.paused_reason
            row.approved_by = entity.approved_by
            row.started_at = entity.started_at
            row.then_nurture = entity.then_nurture
            row.brief = entity.brief
            row.steps = [
                CampaignStep(
                    position=s.position,
                    wait_days=s.wait_days,
                    subject=s.subject,
                    body=s.body,
                )
                for s in entity.steps
            ]
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_entity(row)

    async def save_recipient_drafts(
        self,
        campaign_id: int,
        drafts_by_recipient: dict[int, list[dict]],
        *,
        written_by: str,
    ) -> int:
        updated = 0
        for recipient_id, messages in drafts_by_recipient.items():
            row = await self._session.get(CampaignRecipient, recipient_id)
            if row is None or row.campaign_id != campaign_id:
                continue
            problems = [
                issue["detail"]
                for msg in messages
                for issue in msg.get("issues", [])
                if issue.get("severity") == "block"
            ]
            row.own_text = [{"subject": m.get("subject"), "body": m.get("body", "")} for m in messages]
            row.own_text_by = written_by
            row.own_text_problem = "; ".join(problems) if problems else None
            updated += 1
        await self._session.flush()
        return updated


class SqlAlchemySuppressionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: Suppression) -> SuppressionEntity:
        return SuppressionEntity(
            id=row.id,
            scope=row.scope.value if hasattr(row.scope, "value") else str(row.scope),  # type: ignore[arg-type]
            value=row.value,
            reason=row.reason or "",
            is_active=bool(row.active),
            created_at=row.created_at,
        )

    async def list_active(self, *, limit: int = 500) -> list[SuppressionEntity]:
        stmt = (
            select(Suppression)
            .where(Suppression.active.is_(True))
            .order_by(Suppression.created_at.desc())
            .limit(limit)
        )
        rows = (await self._session.scalars(stmt)).all()
        return [self._to_entity(r) for r in rows]

    async def get_active_sets(self) -> tuple[set[str], set[str]]:
        items = await self.list_active(limit=2000)
        emails: set[str] = set()
        domains: set[str] = set()
        for item in items:
            if item.scope == "email":
                emails.add(normalize_email(item.value))
            else:
                domains.add(normalize_domain(item.value))
        return emails, domains

    async def add(self, entity: SuppressionEntity) -> SuppressionEntity:
        normalized = (
            normalize_email(entity.value)
            if entity.scope == "email"
            else normalize_domain(entity.value)
        )
        existing = await self._session.scalar(
            select(Suppression).where(
                Suppression.scope == SuppressionScope(entity.scope),
                Suppression.normalized_value == normalized,
            )
        )
        if existing is not None:
            existing.active = True
            existing.reason = entity.reason
            await self._session.flush()
            return self._to_entity(existing)

        row = Suppression(
            scope=SuppressionScope(entity.scope),
            value=normalized,
            normalized_value=normalized,
            source=SuppressionSource.MANUAL,
            reason=entity.reason,
            active=True,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_entity(row)

    async def lift(self, suppression_id: int, *, reason: str, actor: str) -> SuppressionEntity | None:
        row = await self._session.get(Suppression, suppression_id)
        if row is None:
            return None
        row.active = False
        row.reason = f"{row.reason} [lifted by {actor}: {reason}]"
        await self._session.flush()
        return self._to_entity(row)


class SqlAlchemySendingPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: SendingPolicy) -> SendingPolicyEntity:
        return SendingPolicyEntity(
            area=row.area,  # type: ignore[arg-type]
            mode=row.mode.value,  # type: ignore[arg-type]
            new_people_a_day=row.new_people_a_day,
            reason=row.reason,
            changed_by=row.changed_by,
            changed_at=row.changed_at,
        )

    async def list_all(self) -> list[SendingPolicyEntity]:
        rows = (await self._session.scalars(select(SendingPolicy))).all()
        return [self._to_entity(r) for r in rows]

    async def get_by_area(self, area: str) -> SendingPolicyEntity | None:
        row = await self._session.get(SendingPolicy, area)
        return self._to_entity(row) if row else None

    async def upsert(self, entity: SendingPolicyEntity) -> SendingPolicyEntity:
        row = await self._session.get(SendingPolicy, entity.area)
        if row is None:
            row = SendingPolicy(
                area=entity.area,
                mode=SendingMode(entity.mode),
                new_people_a_day=entity.new_people_a_day,
                reason=entity.reason,
                changed_by=entity.changed_by,
                changed_at=entity.changed_at,
            )
            self._session.add(row)
        else:
            row.mode = SendingMode(entity.mode)
            row.new_people_a_day = entity.new_people_a_day
            row.reason = entity.reason
            row.changed_by = entity.changed_by
            row.changed_at = entity.changed_at
        await self._session.flush()
        return self._to_entity(row)


class SqlAlchemyCampaignTrackingRepository:
    """Persists campaign recipients, OutreachMessage/SendLedger records, and reverts.

    Bounded-context rule: accesses CRM & Fundraising records strictly via
    injected ContactDirectoryPort / InvestorDirectoryPort adapters — ZERO direct
    imports of Sales* or Investor* ORM models.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        crm_directory: ContactDirectoryPort | None = None,
        investor_directory: InvestorDirectoryPort | None = None,
    ) -> None:
        self._session = session
        self._crm: ContactDirectoryPort = crm_directory or SqlAlchemyCrmDirectoryAdapter(session)
        self._investors: InvestorDirectoryPort = (
            investor_directory or SqlAlchemyInvestorDirectoryAdapter(session)
        )

    async def import_recipients(
        self,
        campaign: CampaignEntity,
        rows: list[ParsedRecipientRow],
        *,
        suppressed_emails: set[str],
        suppressed_domains: set[str],
    ) -> dict[str, int]:
        imported = 0
        skipped_duplicate = 0
        blocked_suppressed = 0
        step1 = campaign.steps[0] if campaign.steps else CampaignStepVO(1, 0, campaign.name, "Hello {{name}}")

        for row in rows:
            domain = normalize_domain(row.email.partition("@")[2])
            if row.email in suppressed_emails or (domain and domain in suppressed_domains):
                blocked_suppressed += 1
                continue

            # Persist custom Excel columns into recipient.note so AI agents can personalize using them
            extra_summary = " | ".join(f"{k}: {v}" for k, v in row.extra.items() if v)
            raw_note = " — ".join(p for p in (row.note, extra_summary) if p) or None
            combined_note = raw_note[:2000] if raw_note else None

            if campaign.audience == "customers":
                contact_id = await self._crm.ensure_contact(
                    email=row.email,
                    full_name=row.full_name,
                    organization=row.organization,
                    role=row.role,
                )
                exists = await self._session.scalar(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == campaign.id,
                        CampaignRecipient.contact_id == contact_id,
                    )
                )
                if exists is not None:
                    skipped_duplicate += 1
                    continue
                recipient = CampaignRecipient(
                    campaign_id=campaign.id,
                    contact_id=contact_id,
                    state=RecipientState.READY,
                    note=combined_note,
                    note_by="excel_import" if combined_note else None,
                )
                self._session.add(recipient)
                await self._session.flush()
                sales_contact_id = contact_id
                investor_person_id = None
            else:
                person_id = await self._investors.ensure_investor(
                    email=row.email,
                    full_name=row.full_name,
                    organization=row.organization,
                    role=row.role,
                )
                exists = await self._session.scalar(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == campaign.id,
                        CampaignRecipient.person_id == person_id,
                    )
                )
                if exists is not None:
                    skipped_duplicate += 1
                    continue
                recipient = CampaignRecipient(
                    campaign_id=campaign.id,
                    person_id=person_id,
                    state=RecipientState.READY,
                    note=combined_note,
                    note_by="excel_import" if combined_note else None,
                )
                self._session.add(recipient)
                await self._session.flush()
                sales_contact_id = None
                investor_person_id = person_id

            subject_tpl = row.subject or step1.subject or campaign.name
            body_tpl = row.body or step1.body
            subject = render_template_text(
                subject_tpl,
                full_name=row.full_name,
                organization=row.organization,
                role=row.role,
                note=row.note,
                sender_name=campaign.sender_name,
            )[:500]
            body = render_template_text(
                body_tpl,
                full_name=row.full_name,
                organization=row.organization,
                role=row.role,
                note=row.note,
                sender_name=campaign.sender_name,
            )
            if row.subject or row.body:
                recipient.own_text = [{"subject": subject, "body": body}]
                recipient.own_text_by = "excel_import"

            msg = OutreachMessage(
                round_id=campaign.round_id,
                sales_contact_id=sales_contact_id,
                recipient_person_id=investor_person_id,
                campaign_recipient_id=recipient.id,
                campaign_position=1,
                sequence_step=1,
                recipient_address=row.email[:300],
                recipient_normalized=row.email[:300],
                subject=subject,
                body_text=body,
                state=MessageState.DRAFT,
            )
            self._session.add(msg)
            imported += 1

        await self._session.flush()
        return {
            "imported": imported,
            "skipped_duplicate": skipped_duplicate,
            "blocked_suppressed": blocked_suppressed,
        }

    async def list_pending_dispatches(self, campaign: CampaignEntity, *, limit: int) -> list[dict]:
        rows = (
            await self._session.execute(
                select(OutreachMessage, CampaignRecipient)
                .join(CampaignRecipient, CampaignRecipient.id == OutreachMessage.campaign_recipient_id)
                .outerjoin(SendLedger, SendLedger.message_id == OutreachMessage.id)
                .where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.state.in_([RecipientState.READY, RecipientState.ACTIVE]),
                    SendLedger.id.is_(None),
                )
                .order_by(OutreachMessage.id.asc())
                .limit(limit)
            )
        ).all()

        return [
            {
                "message_id": msg.id,
                "recipient_id": rec.id,
                "recipient_address": msg.recipient_address,
                "subject": msg.subject,
                "body_text": msg.body_text,
                "step": msg.sequence_step,
            }
            for msg, rec in rows
        ]

    async def approve_campaign_messages(
        self,
        campaign_id: int,
        *,
        approver: str,
    ) -> int:
        now = utcnow()
        rows = (
            await self._session.scalars(
                select(OutreachMessage)
                .join(CampaignRecipient, CampaignRecipient.id == OutreachMessage.campaign_recipient_id)
                .where(
                    CampaignRecipient.campaign_id == campaign_id,
                    OutreachMessage.state.in_([MessageState.DRAFT, MessageState.APPROVED]),
                )
            )
        ).all()
        approved = 0
        for msg in rows:
            digest = content_sha256(msg.subject, msg.body_text)
            existing = await self._session.scalar(
                select(OutreachApproval).where(
                    OutreachApproval.message_id == msg.id,
                    OutreachApproval.content_sha256 == digest,
                    OutreachApproval.status == ApprovalStatus.ACTIVE,
                )
            )
            if existing is None:
                self._session.add(
                    OutreachApproval(
                        message_id=msg.id,
                        content_sha256=digest,
                        approved_by=approver,
                        approved_at=now,
                        status=ApprovalStatus.ACTIVE,
                    )
                )
            msg.state = MessageState.APPROVED
            approved += 1
        await self._session.flush()
        return approved

    async def reserve_dispatch(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        message_id: int,
        recipient_address: str,
        step: int,
        content_sha256: str,
        provider: str,
    ) -> int | None:
        now = utcnow()
        msg = await self._session.get(OutreachMessage, message_id)
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if msg is None or rec is None or rec.campaign_id != campaign_id:
            return None

        # Verify an ACTIVE approval matching the exact content hash exists.
        approval = await self._session.scalar(
            select(OutreachApproval)
            .where(
                OutreachApproval.message_id == msg.id,
                OutreachApproval.content_sha256 == content_sha256,
                OutreachApproval.status == ApprovalStatus.ACTIVE,
            )
            .order_by(OutreachApproval.approved_at.desc())
            .limit(1)
        )
        if approval is None:
            return None

        # Never reserve if a ledger row already exists for this message.
        existing_ledger = await self._session.scalar(
            select(SendLedger).where(SendLedger.message_id == msg.id).limit(1)
        )
        if existing_ledger is not None:
            return None

        ledger = SendLedger(
            message_id=msg.id,
            approval_id=approval.id,
            approval_sha256=content_sha256,
            recipient_person_id=msg.recipient_person_id,
            recipient_address=recipient_address,
            recipient_normalized=normalize_email(recipient_address),
            sequence_step=step,
            provider=provider,
            dispatch_status=DispatchStatus.RESERVED,
            reserved_at=now,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(ledger)
                await self._session.flush()
        except IntegrityError:
            return None

        # Conditional claim RESERVED -> DISPATCHING
        claim = await self._session.execute(
            update(SendLedger)
            .where(
                SendLedger.id == ledger.id,
                SendLedger.dispatch_status == DispatchStatus.RESERVED,
            )
            .values(
                dispatch_status=DispatchStatus.DISPATCHING,
                dispatch_started_at=now,
            )
        )
        if claim.rowcount != 1:
            return None
        await self._session.flush()
        return ledger.id

    async def complete_dispatch(
        self,
        ledger_id: int,
        *,
        status: Literal["sent", "failed_safe", "ambiguous"],
        provider_message_id: str | None = None,
        thread_id: str | None = None,
        rfc_message_id: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        now = utcnow()
        ledger = await self._session.get(SendLedger, ledger_id)
        if ledger is None:
            return
        # Never overwrite terminal SENT or AMBIGUOUS states.
        if ledger.dispatch_status in {DispatchStatus.SENT, DispatchStatus.AMBIGUOUS}:
            return

        status_map = {
            "sent": DispatchStatus.SENT,
            "failed_safe": DispatchStatus.FAILED_PRE_DISPATCH,
            "ambiguous": DispatchStatus.AMBIGUOUS,
        }
        ledger.dispatch_status = status_map[status]
        ledger.provider_message_id = provider_message_id
        ledger.thread_id = thread_id
        ledger.rfc_message_id = rfc_message_id
        ledger.error_code = error_code
        ledger.error_detail = error_detail
        if status == "sent":
            ledger.completed_at = now

        msg = await self._session.get(OutreachMessage, ledger.message_id)
        if msg is not None:
            if status == "sent":
                msg.state = MessageState.SENT
                if msg.campaign_recipient_id:
                    rec = await self._session.get(CampaignRecipient, msg.campaign_recipient_id)
                    if rec is not None and rec.state == RecipientState.READY:
                        rec.state = RecipientState.ACTIVE
            elif status == "failed_safe":
                msg.state = MessageState.FAILED_SAFE
        await self._session.flush()

    async def stage_next_steps(
        self,
        campaign: CampaignEntity,
        *,
        now: datetime | None = None,
    ) -> int:
        if campaign.id is None or campaign.state != "active" or len(campaign.steps) <= 1:
            return 0
        current = now or utcnow()
        steps_by_pos = {s.position: s for s in campaign.steps}
        recipients = (
            await self._session.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.state == RecipientState.ACTIVE,
                )
            )
        ).all()

        staged = 0
        for rec in recipients:
            msgs = (
                await self._session.scalars(
                    select(OutreachMessage)
                    .where(OutreachMessage.campaign_recipient_id == rec.id)
                    .order_by(OutreachMessage.sequence_step.desc())
                )
            ).all()
            if not msgs:
                continue
            latest = msgs[0]
            next_pos = latest.sequence_step + 1
            next_step = steps_by_pos.get(next_pos)
            if next_step is None:
                continue
            # Previous step must be SENT and wait_days must have elapsed.
            prev_ledger = await self._session.scalar(
                select(SendLedger).where(
                    SendLedger.message_id == latest.id,
                    SendLedger.dispatch_status == DispatchStatus.SENT,
                )
            )
            if prev_ledger is None or prev_ledger.completed_at is None:
                continue
            due_at = prev_ledger.completed_at + timedelta(days=next_step.wait_days)
            if current < due_at:
                continue

            full_name = "there"
            organization = ""
            role = None
            if rec.contact_id:
                summary = await self._crm.get_contact_summary(rec.contact_id)
                if summary:
                    full_name = summary.full_name
                    role = summary.role
                    organization = summary.organization
            elif rec.person_id:
                summary = await self._investors.get_investor_summary(rec.person_id)
                if summary:
                    full_name = summary.full_name
                    role = summary.role
                    organization = summary.organization

            subject = render_template_text(
                next_step.subject or f"Re: {latest.subject}",
                full_name=full_name,
                organization=organization,
                role=role,
                note=rec.note,
                sender_name=campaign.sender_name,
            )
            body = render_template_text(
                next_step.body,
                full_name=full_name,
                organization=organization,
                role=role,
                note=rec.note,
                sender_name=campaign.sender_name,
            )
            new_msg = OutreachMessage(
                round_id=latest.round_id,
                sales_contact_id=latest.sales_contact_id,
                recipient_person_id=latest.recipient_person_id,
                campaign_recipient_id=rec.id,
                campaign_position=next_pos,
                sequence_step=next_pos,
                recipient_address=latest.recipient_address,
                recipient_normalized=latest.recipient_normalized,
                subject=subject,
                body_text=body,
                state=MessageState.APPROVED if campaign.approved_by else MessageState.DRAFT,
            )
            self._session.add(new_msg)
            await self._session.flush()
            if campaign.approved_by:
                self._session.add(
                    OutreachApproval(
                        message_id=new_msg.id,
                        content_sha256=content_sha256(subject, body),
                        approved_by=campaign.approved_by,
                        approved_at=current,
                        status=ApprovalStatus.ACTIVE,
                    )
                )
            staged += 1
        await self._session.flush()
        return staged

    async def count_sent_today(self, campaign_id: int | None = None) -> int:
        day_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = (
            select(func.count(SendLedger.id))
            .where(
                SendLedger.dispatch_status == DispatchStatus.SENT,
                SendLedger.completed_at >= day_start,
            )
        )
        if campaign_id is not None:
            stmt = (
                stmt.join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
                .join(CampaignRecipient, CampaignRecipient.id == OutreachMessage.campaign_recipient_id)
                .where(CampaignRecipient.campaign_id == campaign_id)
            )
        return int((await self._session.scalar(stmt)) or 0)

    async def is_suppressed(self, email: str) -> bool:
        norm_email = normalize_email(email)
        norm_domain = normalize_domain(norm_email.partition("@")[2])
        scopes_match = [
            (Suppression.scope == SuppressionScope.EMAIL)
            & (Suppression.normalized_value == norm_email),
            Suppression.scope == SuppressionScope.GLOBAL,
        ]
        if norm_domain:
            scopes_match.append(
                (Suppression.scope == SuppressionScope.DOMAIN)
                & (Suppression.normalized_value == norm_domain)
            )
        from sqlalchemy import or_

        found = await self._session.scalar(
            select(Suppression.id)
            .where(Suppression.active.is_(True), or_(*scopes_match))
            .limit(1)
        )
        return found is not None

    async def last_sent_within_days(
        self, email: str, *, days: int
    ) -> datetime | None:
        if days <= 0:
            return None
        norm_email = normalize_email(email)
        cutoff = utcnow() - timedelta(days=days)
        ts = await self._session.scalar(
            select(func.coalesce(SendLedger.completed_at, SendLedger.reserved_at))
            .where(
                SendLedger.recipient_normalized == norm_email,
                SendLedger.dispatch_status.in_(
                    [DispatchStatus.SENT, DispatchStatus.DISPATCHING, DispatchStatus.AMBIGUOUS]
                ),
                func.coalesce(SendLedger.completed_at, SendLedger.reserved_at) >= cutoff,
            )
            .order_by(func.coalesce(SendLedger.completed_at, SendLedger.reserved_at).desc())
            .limit(1)
        )
        return ts

    async def list_sent_history(
        self,
        *,
        search: str | None = None,
        status: str | None = None,
        days: int | None = None,
        limit: int = 200,
    ) -> list[dict]:
        stmt = (
            select(SendLedger, OutreachMessage, Campaign)
            .outerjoin(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
            .outerjoin(
                CampaignRecipient,
                CampaignRecipient.id == OutreachMessage.campaign_recipient_id,
            )
            .outerjoin(Campaign, Campaign.id == CampaignRecipient.campaign_id)
            .order_by(SendLedger.reserved_at.desc())
            .limit(limit)
        )
        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            stmt = stmt.where(func.lower(SendLedger.recipient_normalized).like(needle))
        if status and status.strip():
            stmt = stmt.where(SendLedger.dispatch_status == DispatchStatus(status.strip().lower()))
        if days is not None and days > 0:
            cutoff = utcnow() - timedelta(days=days)
            stmt = stmt.where(SendLedger.reserved_at >= cutoff)

        rows = (await self._session.execute(stmt)).all()
        return [
            {
                "ledger_id": ledger.id,
                "campaign_id": camp.id if camp else None,
                "campaign_name": camp.name if camp else None,
                "recipient_email": ledger.recipient_address,
                "subject": msg.subject if msg else None,
                "sequence_step": ledger.sequence_step,
                "provider": ledger.provider,
                "status": (
                    ledger.dispatch_status.value
                    if hasattr(ledger.dispatch_status, "value")
                    else str(ledger.dispatch_status)
                ),
                "sent_at": ledger.completed_at,
                "reserved_at": ledger.reserved_at,
                "thread_id": ledger.thread_id,
                "error_detail": ledger.error_detail,
            }
            for ledger, msg, camp in rows
        ]

    async def record_dispatch_result(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        message_id: int,
        recipient_address: str,
        step: int,
        approver: str,
        content_sha256: str,
        provider: str,
        provider_message_id: str | None,
        thread_id: str | None,
        rfc_message_id: str | None,
        success: bool,
        error_detail: str | None = None,
    ) -> None:
        now = utcnow()
        msg = await self._session.get(OutreachMessage, message_id)
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if msg is None or rec is None:
            return

        approval = OutreachApproval(
            message_id=msg.id,
            content_sha256=content_sha256,
            approved_by=approver,
            approved_at=now,
            status=ApprovalStatus.ACTIVE,
        )
        self._session.add(approval)
        await self._session.flush()

        ledger = SendLedger(
            message_id=msg.id,
            approval_id=approval.id,
            approval_sha256=content_sha256,
            recipient_person_id=msg.recipient_person_id,
            recipient_address=recipient_address,
            recipient_normalized=normalize_email(recipient_address),
            sequence_step=step,
            provider=provider,
            provider_message_id=provider_message_id,
            thread_id=thread_id,
            rfc_message_id=rfc_message_id,
            dispatch_status=DispatchStatus.SENT if success else DispatchStatus.FAILED_PRE_DISPATCH,
            reserved_at=now,
            dispatch_started_at=now,
            completed_at=now if success else None,
            error_code=None if success else "send_failed",
            error_detail=error_detail,
        )
        self._session.add(ledger)
        msg.state = MessageState.SENT if success else MessageState.DRAFT
        if success and rec.state == RecipientState.READY:
            rec.state = RecipientState.ACTIVE
        await self._session.flush()

    async def list_sent_threads(self, campaign_id: int) -> dict[str, dict]:
        rows = (
            await self._session.execute(
                select(SendLedger, OutreachMessage, CampaignRecipient)
                .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
                .join(CampaignRecipient, CampaignRecipient.id == OutreachMessage.campaign_recipient_id)
                .where(
                    CampaignRecipient.campaign_id == campaign_id,
                    SendLedger.dispatch_status == DispatchStatus.SENT,
                    SendLedger.thread_id.is_not(None),
                )
            )
        ).all()
        return {
            ledger.thread_id: {
                "recipient_id": rec.id,
                "message_id": msg.id,
                "email": msg.recipient_normalized,
            }
            for ledger, msg, rec in rows
            if ledger.thread_id
        }

    async def record_revert(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        audience: AudienceType,
        reply_class: str,
        reply_text: str,
        replied_at: datetime,
    ) -> None:
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if rec is None or rec.campaign_id != campaign_id:
            return
        rec.state = RecipientState.REPLIED
        rec.stopped_reason = f"Reverted ({reply_class})"

        snippet = reply_text.strip()[:500]
        if audience == "customers" and rec.contact_id:
            await self._crm.record_reply_activity(
                contact_id=rec.contact_id,
                lead_id=rec.lead_id,
                reply_class=reply_class,
                snippet=snippet,
                occurred_at=replied_at,
                actor="mail_sync",
            )
        elif audience == "investors" and rec.person_id:
            await self._investors.record_reply_activity(
                person_id=rec.person_id,
                target_id=rec.target_id,
                reply_class=reply_class,
                snippet=snippet,
                occurred_at=replied_at,
                actor="mail_sync",
            )
        await self._session.flush()

    async def list_tracking_records(self, campaign_id: int) -> list[EmailTrackingRecord]:
        rows = (
            await self._session.execute(
                select(CampaignRecipient, OutreachMessage, SendLedger)
                .outerjoin(OutreachMessage, OutreachMessage.campaign_recipient_id == CampaignRecipient.id)
                .outerjoin(SendLedger, SendLedger.message_id == OutreachMessage.id)
                .where(CampaignRecipient.campaign_id == campaign_id)
                .order_by(CampaignRecipient.id.asc())
            )
        ).all()

        records: list[EmailTrackingRecord] = []
        for rec, msg, ledger in rows:
            full_name = "Recipient"
            organization = "—"
            role = None
            email = msg.recipient_address if msg else "—"
            reply_class = None
            replied_at = None
            reply_snippet = None

            if rec.contact_id:
                summary = await self._crm.get_contact_summary(rec.contact_id)
                if summary:
                    full_name = summary.full_name
                    role = summary.role
                    email = summary.email or email
                    organization = summary.organization
                    reply_class = summary.last_reply_class
                    replied_at = summary.last_replied_at
                    reply_snippet = summary.last_reply_snippet
            elif rec.person_id:
                summary = await self._investors.get_investor_summary(rec.person_id)
                if summary:
                    full_name = summary.full_name
                    role = summary.role
                    email = summary.email or email
                    organization = summary.organization
                    reply_class = summary.last_reply_class
                    replied_at = summary.last_replied_at
                    reply_snippet = summary.last_reply_snippet

            reverted = rec.state == RecipientState.REPLIED or reply_class is not None
            if reverted:
                status = "reverted"
            elif ledger and ledger.dispatch_status == DispatchStatus.SENT:
                status = "sent"
            elif ledger and ledger.dispatch_status == DispatchStatus.AMBIGUOUS:
                status = "ambiguous"
            elif ledger and ledger.dispatch_status == DispatchStatus.FAILED_PRE_DISPATCH:
                status = "failed"
            else:
                status = "queued"

            records.append(
                EmailTrackingRecord(
                    recipient_id=rec.id,
                    message_id=msg.id if msg else None,
                    full_name=full_name,
                    email=email,
                    organization=organization,
                    role=role,
                    step=msg.sequence_step if msg else 1,
                    subject=msg.subject if msg else "(not drafted)",
                    body_preview=(msg.body_text[:180] if msg and msg.body_text else ""),
                    body_text=(msg.body_text if msg and msg.body_text else ""),
                    note=rec.note,
                    status=status,  # type: ignore[arg-type]
                    sent_at=ledger.completed_at if ledger else None,
                    provider=ledger.provider if ledger else None,
                    provider_message_id=ledger.provider_message_id if ledger else None,
                    thread_id=ledger.thread_id if ledger else None,
                    reverted=reverted,
                    reply_class=reply_class,
                    replied_at=replied_at,
                    reply_snippet=reply_snippet,
                    error_detail=ledger.error_detail if ledger else None,
                )
            )
        return records

    async def update_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        subject: str,
        body_text: str,
        written_by: str,
        problem: str | None = None,
    ) -> bool:
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if rec is None or rec.campaign_id != campaign_id:
            return False
        rec.own_text = [{"subject": subject, "body": body_text}]
        rec.own_text_by = written_by
        rec.own_text_problem = problem

        msg = await self._session.scalar(
            select(OutreachMessage)
            .where(OutreachMessage.campaign_recipient_id == recipient_id)
            .order_by(OutreachMessage.id.asc())
            .limit(1)
        )
        if msg is not None:
            msg.subject = subject
            msg.body_text = body_text
            # Editing message text revokes prior content-bound approvals so
            # unreviewed changes cannot be dispatched until re-approved.
            await self._session.execute(
                update(OutreachApproval)
                .where(
                    OutreachApproval.message_id == msg.id,
                    OutreachApproval.status == ApprovalStatus.ACTIVE,
                )
                .values(status=ApprovalStatus.REVOKED)
            )
            if msg.state == MessageState.APPROVED:
                msg.state = MessageState.DRAFT
        await self._session.flush()
        return True

    async def update_recipient_note(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        note: str,
        note_by: str,
    ) -> bool:
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if rec is None or rec.campaign_id != campaign_id:
            return False
        rec.note = note[:2000]
        rec.note_by = note_by[:120]
        await self._session.flush()
        return True

    async def delete_recipient(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
    ) -> Literal["deleted", "not_found", "already_sent"]:
        rec = await self._session.get(CampaignRecipient, recipient_id)
        if rec is None or rec.campaign_id != campaign_id:
            return "not_found"

        msg_ids = list(
            (
                await self._session.scalars(
                    select(OutreachMessage.id).where(
                        OutreachMessage.campaign_recipient_id == rec.id
                    )
                )
            ).all()
        )
        if msg_ids:
            protected = await self._session.scalar(
                select(SendLedger.id)
                .where(
                    SendLedger.message_id.in_(msg_ids),
                    SendLedger.dispatch_status.in_(
                        [
                            DispatchStatus.SENT,
                            DispatchStatus.DISPATCHING,
                            DispatchStatus.AMBIGUOUS,
                        ]
                    ),
                )
                .limit(1)
            )
            if protected is not None:
                return "already_sent"

            await self._session.execute(
                delete(SendLedger).where(SendLedger.message_id.in_(msg_ids))
            )
            await self._session.execute(
                delete(OutreachApproval).where(OutreachApproval.message_id.in_(msg_ids))
            )
            await self._session.execute(
                delete(OutreachMessage).where(OutreachMessage.id.in_(msg_ids))
            )

        await self._session.delete(rec)
        await self._session.flush()
        return "deleted"

    async def clear_unsent_recipients(
        self,
        *,
        campaign_id: int,
    ) -> dict[str, int]:
        rec_ids = list(
            (
                await self._session.scalars(
                    select(CampaignRecipient.id).where(
                        CampaignRecipient.campaign_id == campaign_id
                    )
                )
            ).all()
        )
        deleted = 0
        kept_sent = 0
        for rid in rec_ids:
            outcome = await self.delete_recipient(campaign_id=campaign_id, recipient_id=rid)
            if outcome == "deleted":
                deleted += 1
            elif outcome == "already_sent":
                kept_sent += 1
        return {"deleted": deleted, "kept_sent": kept_sent}


class SqlAlchemyDispatchJobRepository:
    """Persists async campaign dispatch jobs and writes outbox events atomically."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._outbox = OutboxWriter(session)

    @staticmethod
    def _to_entity(row: CampaignDispatchJob) -> DispatchJobEntity:
        return DispatchJobEntity(
            id=row.id,
            campaign_id=row.campaign_id,
            requested_by=row.requested_by,
            dry_run=bool(row.dry_run),
            limit=row.limit,
            idempotency_key=row.idempotency_key,
            status=row.status,  # type: ignore[arg-type]
            attempted=row.attempted,
            sent=row.sent,
            failed=row.failed,
            ambiguous=row.ambiguous,
            skipped_suppressed=row.skipped_suppressed,
            provider=row.provider,
            error_detail=row.error_detail,
            results=list(row.results or []),
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
        )

    async def enqueue_dispatch_job(
        self,
        *,
        campaign_id: int,
        requested_by: str,
        limit: int,
        dry_run: bool,
        idempotency_key: str | None = None,
    ) -> tuple[DispatchJobEntity, str]:
        def _assert_same_payload(existing_row: CampaignDispatchJob) -> None:
            if existing_row.limit != limit or bool(existing_row.dry_run) != bool(dry_run):
                raise ValidationError(
                    "Idempotency-Key was already used with a different dispatch payload "
                    f"(limit={existing_row.limit}, dry_run={bool(existing_row.dry_run)})."
                )

        if idempotency_key:
            existing = await self._session.scalar(
                select(CampaignDispatchJob).where(
                    CampaignDispatchJob.campaign_id == campaign_id,
                    CampaignDispatchJob.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                _assert_same_payload(existing)
                dedupe = f"campaign.dispatch:{campaign_id}:{existing.id}"
                return self._to_entity(existing), dedupe

        row = CampaignDispatchJob(
            campaign_id=campaign_id,
            requested_by=requested_by,
            idempotency_key=idempotency_key,
            dry_run=dry_run,
            limit=limit,
            status="queued",
            results=[],
            created_at=utcnow(),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError:
            if idempotency_key:
                raced = await self._session.scalar(
                    select(CampaignDispatchJob).where(
                        CampaignDispatchJob.campaign_id == campaign_id,
                        CampaignDispatchJob.idempotency_key == idempotency_key,
                    )
                )
                if raced is not None:
                    _assert_same_payload(raced)
                    dedupe = f"campaign.dispatch:{campaign_id}:{raced.id}"
                    return self._to_entity(raced), dedupe
            raise

        dedupe = f"campaign.dispatch:{campaign_id}:{row.id}"
        await self._outbox.publish(
            event_type="campaign.dispatch_requested",
            aggregate_type="campaign",
            aggregate_id=campaign_id,
            payload={
                "job_id": row.id,
                "campaign_id": campaign_id,
                "requested_by": requested_by,
                "limit": limit,
                "dry_run": dry_run,
            },
            dedupe_key=dedupe,
        )
        await self._session.flush()
        return self._to_entity(row), dedupe

    async def get_dispatch_job(
        self, campaign_id: int, job_id: int
    ) -> DispatchJobEntity | None:
        row = await self._session.get(CampaignDispatchJob, job_id)
        if row is None or row.campaign_id != campaign_id:
            return None
        return self._to_entity(row)

    async def list_dispatch_jobs(
        self, campaign_id: int, *, limit: int = 20
    ) -> list[DispatchJobEntity]:
        rows = (
            await self._session.scalars(
                select(CampaignDispatchJob)
                .where(CampaignDispatchJob.campaign_id == campaign_id)
                .order_by(CampaignDispatchJob.created_at.desc())
                .limit(limit)
            )
        ).all()
        return [self._to_entity(r) for r in rows]

    async def update_dispatch_job(self, job: DispatchJobEntity) -> None:
        if job.id is None:
            return
        row = await self._session.get(CampaignDispatchJob, job.id)
        if row is None:
            return
        row.status = job.status
        row.attempted = job.attempted
        row.sent = job.sent
        row.failed = job.failed
        row.ambiguous = job.ambiguous
        row.skipped_suppressed = job.skipped_suppressed
        row.provider = job.provider
        row.error_detail = job.error_detail
        row.results = job.results
        row.started_at = job.started_at
        row.finished_at = job.finished_at
        await self._session.flush()
