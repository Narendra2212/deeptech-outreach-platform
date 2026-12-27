"""SQLAlchemy Repository Adapters — the ONLY layer touching ORM models.

Swapping SQLAlchemy for pure SQL / dbmate later requires editing ONLY this file.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    ApprovalStatus,
    DispatchStatus,
    MessageState,
    SuppressionScope,
    SuppressionSource,
)
from src.database.models import (
    InvestorFirm,
    InvestorPerson,
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.database.types import utcnow
from src.investors.models import InvestorActivity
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
from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    CampaignStepVO,
    EmailTrackingRecord,
    SendingPolicyEntity,
    SuppressionEntity,
)
from src.platform.utils.domain import normalize_domain, normalize_email
from src.platform.utils.excel_parser import ParsedRecipientRow, render_template_text
from src.sales.enums import ActivityKind, ReplyClass
from src.sales.models import SalesAccount, SalesActivity, SalesContact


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


def _to_reply_class(value: str) -> ReplyClass:
    mapping = {
        "interested": ReplyClass.INTERESTED,
        "question": ReplyClass.QUESTION,
        "not_now": ReplyClass.NOT_NOW,
        "out_of_office": ReplyClass.OUT_OF_OFFICE,
        "bounce": ReplyClass.BOUNCE,
        "unsubscribe": ReplyClass.UNSUBSCRIBE,
    }
    return mapping.get(value.lower(), ReplyClass.OTHER)


class SqlAlchemyCampaignTrackingRepository:
    """Persists Excel recipients, OutreachMessage/SendLedger records, and Gmail reverts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _ensure_sales_contact(self, row: ParsedRecipientRow) -> SalesContact:
        existing = await self._session.scalar(
            select(SalesContact).where(func.lower(SalesContact.email) == row.email)
        )
        if existing is not None:
            return existing

        norm_org = row.organization.strip().lower()
        domain = normalize_domain(row.email.partition("@")[2])
        account = await self._session.scalar(
            select(SalesAccount).where(
                (SalesAccount.domain == domain) | (SalesAccount.normalized_name == norm_org)
            )
        )
        if account is None:
            account = SalesAccount(
                name=row.organization,
                normalized_name=norm_org,
                domain=domain or None,
                source_kind="excel_import",
            )
            self._session.add(account)
            await self._session.flush()

        contact = SalesContact(
            account_id=account.id,
            full_name=row.full_name,
            title=row.role,
            email=row.email,
            source_kind="excel_import",
        )
        self._session.add(contact)
        await self._session.flush()
        return contact

    async def _ensure_investor_person(self, row: ParsedRecipientRow) -> InvestorPerson:
        existing = await self._session.scalar(
            select(InvestorPerson).where(func.lower(InvestorPerson.work_email) == row.email)
        )
        if existing is not None:
            return existing

        firm = await self._session.scalar(
            select(InvestorFirm).where(func.lower(InvestorFirm.name) == row.organization.lower())
        )
        if firm is None:
            firm = InvestorFirm(name=row.organization, investor_type="vc")
            self._session.add(firm)
            await self._session.flush()

        person = InvestorPerson(
            firm_id=firm.id,
            full_name=row.full_name,
            title=row.role,
            work_email=row.email,
        )
        self._session.add(person)
        await self._session.flush()
        return person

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
            combined_note = " — ".join(p for p in (row.note, extra_summary) if p) or None

            if campaign.audience == "customers":
                contact = await self._ensure_sales_contact(row)
                exists = await self._session.scalar(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == campaign.id,
                        CampaignRecipient.contact_id == contact.id,
                    )
                )
                if exists is not None:
                    skipped_duplicate += 1
                    continue
                recipient = CampaignRecipient(
                    campaign_id=campaign.id,
                    contact_id=contact.id,
                    state=RecipientState.READY,
                    note=combined_note,
                    note_by="excel_import" if combined_note else None,
                )
                self._session.add(recipient)
                await self._session.flush()
                sales_contact_id = contact.id
                investor_person_id = None
            else:
                person = await self._ensure_investor_person(row)
                exists = await self._session.scalar(
                    select(CampaignRecipient).where(
                        CampaignRecipient.campaign_id == campaign.id,
                        CampaignRecipient.person_id == person.id,
                    )
                )
                if exists is not None:
                    skipped_duplicate += 1
                    continue
                recipient = CampaignRecipient(
                    campaign_id=campaign.id,
                    person_id=person.id,
                    state=RecipientState.READY,
                    note=combined_note,
                    note_by="excel_import" if combined_note else None,
                )
                self._session.add(recipient)
                await self._session.flush()
                sales_contact_id = None
                investor_person_id = person.id

            subject_tpl = row.subject or step1.subject or campaign.name
            body_tpl = row.body or step1.body
            subject = render_template_text(
                subject_tpl,
                full_name=row.full_name,
                organization=row.organization,
                role=row.role,
                note=row.note,
                sender_name=campaign.sender_name,
            )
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
                recipient_address=row.email,
                recipient_normalized=row.email,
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
            dispatch_status=DispatchStatus.SENT if success else DispatchStatus.FAILED_SAFE,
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

        rc = _to_reply_class(reply_class)
        snippet = reply_text.strip()[:500]
        if audience == "customers" and rec.contact_id:
            contact = await self._session.get(SalesContact, rec.contact_id)
            if contact:
                self._session.add(
                    SalesActivity(
                        occurred_at=replied_at,
                        kind=ActivityKind.REPLY,
                        account_id=contact.account_id,
                        contact_id=contact.id,
                        lead_id=rec.lead_id,
                        summary=snippet,
                        actor="gmail_sync",
                        reply_class=rc,
                    )
                )
        elif audience == "investors" and rec.person_id:
            person = await self._session.get(InvestorPerson, rec.person_id)
            if person:
                self._session.add(
                    InvestorActivity(
                        occurred_at=replied_at,
                        kind=ActivityKind.REPLY,
                        firm_id=person.firm_id,
                        person_id=person.id,
                        target_id=rec.target_id,
                        summary=snippet,
                        actor="gmail_sync",
                        reply_class=rc,
                    )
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
                contact = await self._session.get(SalesContact, rec.contact_id)
                if contact:
                    full_name = contact.full_name
                    role = contact.title
                    email = contact.email or email
                    acc = await self._session.get(SalesAccount, contact.account_id)
                    if acc:
                        organization = acc.name
                act = await self._session.scalar(
                    select(SalesActivity)
                    .where(SalesActivity.contact_id == rec.contact_id, SalesActivity.reply_class.is_not(None))
                    .order_by(SalesActivity.occurred_at.desc())
                    .limit(1)
                )
                if act:
                    reply_class = act.reply_class.value if act.reply_class else None
                    replied_at = act.occurred_at
                    reply_snippet = act.summary
            elif rec.person_id:
                person = await self._session.get(InvestorPerson, rec.person_id)
                if person:
                    full_name = person.full_name
                    role = person.title
                    email = person.work_email or email
                    if person.firm_id:
                        firm = await self._session.get(InvestorFirm, person.firm_id)
                        if firm:
                            organization = firm.name
                act = await self._session.scalar(
                    select(InvestorActivity)
                    .where(InvestorActivity.person_id == rec.person_id, InvestorActivity.reply_class.is_not(None))
                    .order_by(InvestorActivity.occurred_at.desc())
                    .limit(1)
                )
                if act:
                    reply_class = act.reply_class.value if act.reply_class else None
                    replied_at = act.occurred_at
                    reply_snippet = act.summary

            reverted = rec.state == RecipientState.REPLIED or reply_class is not None
            if reverted:
                status = "reverted"
            elif ledger and ledger.dispatch_status == DispatchStatus.SENT:
                status = "sent"
            elif ledger and ledger.dispatch_status in {DispatchStatus.FAILED_SAFE, DispatchStatus.AMBIGUOUS}:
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
        await self._session.flush()
        return True
