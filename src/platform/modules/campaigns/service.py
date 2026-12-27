"""Application Services / Use Cases for Email Campaigns (SRP + DIP).

Dependency rule:
- Depends ONLY on domain.py and ports.py (abstract interfaces).
- ZERO SQLAlchemy, ZERO FastAPI, ZERO HTTP imports.
- 100% unit-testable with in-memory repositories (no DB required).
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import datetime

from src.platform.clients.mail_sender import (
    DryRunMailSenderAdapter,
    MailSenderPort,
    classify_revert_text,
)
from src.platform.errors import ConflictError, NotFoundError, ValidationError
from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    CampaignStepVO,
    EmailTrackingRecord,
    SendingModeType,
    SendingPolicyEntity,
    SuppressionEntity,
)
from src.platform.modules.campaigns.ports import (
    CampaignRepositoryPort,
    CampaignTrackingRepositoryPort,
    SendingPolicyRepositoryPort,
    SuppressionRepositoryPort,
)
from src.platform.utils.domain import normalize_domain, normalize_email
from src.platform.utils.excel_parser import ParsedRecipientRow, parse_recipient_sheet


class CampaignService:
    def __init__(self, repo: CampaignRepositoryPort) -> None:
        self._repo = repo

    async def list_campaigns(
        self,
        *,
        audiences: list[AudienceType],
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CampaignEntity], int]:
        return await self._repo.list_campaigns(audiences=audiences, limit=limit, offset=offset)

    async def get_campaign(self, campaign_id: int) -> CampaignEntity:
        entity = await self._repo.get_by_id(campaign_id)
        if entity is None:
            raise NotFoundError(f"Campaign {campaign_id} not found.")
        return entity

    async def create_campaign(
        self,
        *,
        name: str,
        audience: AudienceType,
        sender_name: str,
        created_by: str,
        steps: list[CampaignStepVO],
        daily_limit: int = 20,
        round_id: int | None = None,
        then_nurture: bool = False,
        brief: dict | None = None,
    ) -> CampaignEntity:
        entity = CampaignEntity(
            id=None,
            name=name,
            audience=audience,
            sender_name=sender_name,
            created_by=created_by,
            state="draft",
            daily_limit=daily_limit,
            round_id=round_id,
            then_nurture=then_nurture,
            brief=brief,
            steps=steps,
        )
        return await self._repo.save(entity)

    async def update_campaign(
        self,
        campaign_id: int,
        *,
        name: str | None = None,
        sender_name: str | None = None,
        daily_limit: int | None = None,
        then_nurture: bool | None = None,
        steps: list[CampaignStepVO] | None = None,
    ) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        if entity.state not in {"draft", "paused"}:
            raise ConflictError(f"Cannot edit campaign while in state '{entity.state}'.")
        if name is not None:
            entity.name = name
        if sender_name is not None:
            entity.sender_name = sender_name
        if daily_limit is not None:
            if daily_limit < 1 or daily_limit > 50:
                raise ValidationError("daily_limit must be between 1 and 50.")
            entity.daily_limit = daily_limit
        if then_nurture is not None:
            entity.then_nurture = then_nurture
        if steps is not None:
            entity.steps = steps
        return await self._repo.save(entity)

    async def submit_for_approval(self, campaign_id: int) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        entity.transition_to("pending_approval")
        return await self._repo.save(entity)

    async def reopen_as_draft(self, campaign_id: int) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        entity.transition_to("draft")
        return await self._repo.save(entity)

    async def approve_and_start(self, campaign_id: int, *, approver: str) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        if entity.state == "draft":
            entity.transition_to("pending_approval")
        entity.transition_to("active", actor=approver)
        return await self._repo.save(entity)

    async def pause(self, campaign_id: int, *, reason: str) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        entity.transition_to("paused", reason=reason)
        return await self._repo.save(entity)

    async def resume(self, campaign_id: int, *, actor: str) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        entity.transition_to("active", actor=actor)
        return await self._repo.save(entity)

    async def cancel(self, campaign_id: int, *, reason: str) -> CampaignEntity:
        entity = await self.get_campaign(campaign_id)
        entity.transition_to("cancelled", reason=reason)
        return await self._repo.save(entity)

    async def save_ai_drafts(
        self,
        campaign_id: int,
        drafts_by_recipient: dict[int, list[dict]],
        *,
        written_by: str = "ai",
    ) -> int:
        entity = await self.get_campaign(campaign_id)
        if entity.state not in {"draft", "pending_approval"}:
            raise ConflictError(f"Cannot attach AI drafts while campaign is '{entity.state}'.")
        return await self._repo.save_recipient_drafts(
            campaign_id, drafts_by_recipient, written_by=written_by
        )


class SuppressionService:
    def __init__(self, repo: SuppressionRepositoryPort) -> None:
        self._repo = repo

    async def list_active(self, *, limit: int = 500) -> list[SuppressionEntity]:
        return await self._repo.list_active(limit=limit)

    async def get_active_sets(self) -> tuple[set[str], set[str]]:
        return await self._repo.get_active_sets()

    async def add_suppression(self, *, scope: str, value: str, reason: str) -> SuppressionEntity:
        if scope not in {"email", "domain"}:
            raise ValidationError("Suppression scope must be 'email' or 'domain'.")
        entity = SuppressionEntity(id=None, scope=scope, value=value, reason=reason)  # type: ignore[arg-type]
        return await self._repo.add(entity)

    async def lift_suppression(self, suppression_id: int, *, reason: str, actor: str) -> SuppressionEntity:
        lifted = await self._repo.lift(suppression_id, reason=reason, actor=actor)
        if lifted is None:
            raise NotFoundError(f"Suppression {suppression_id} not found.")
        return lifted


class SendingPolicyService:
    def __init__(self, repo: SendingPolicyRepositoryPort) -> None:
        self._repo = repo

    async def list_all(self) -> list[SendingPolicyEntity]:
        existing = {p.area: p for p in await self._repo.list_all()}
        now = datetime.utcnow()
        out: list[SendingPolicyEntity] = []
        for area in ("sales", "fundraising"):
            out.append(
                existing.get(
                    area,
                    SendingPolicyEntity(
                        area=area,  # type: ignore[arg-type]
                        mode="approval",
                        new_people_a_day=5,
                        reason="Default policy",
                        changed_by="system",
                        changed_at=now,
                    ),
                )
            )
        return out

    async def update_policy(
        self,
        *,
        area: str,
        mode: SendingModeType,
        new_people_a_day: int,
        reason: str,
        actor: str,
    ) -> SendingPolicyEntity:
        if area not in {"sales", "fundraising"}:
            raise ValidationError("Area must be 'sales' or 'fundraising'.")
        entity = SendingPolicyEntity(
            area=area,  # type: ignore[arg-type]
            mode=mode,
            new_people_a_day=new_people_a_day,
            reason=reason,
            changed_by=actor,
            changed_at=datetime.utcnow(),
        )
        return await self._repo.upsert(entity)


class CampaignTrackingService:
    """Pure application service for Excel import, Gmail sending, revert sync, and Recharts analytics."""

    def __init__(
        self,
        *,
        campaigns: CampaignService,
        tracking_repo: CampaignTrackingRepositoryPort,
        suppressions: SuppressionService,
        mail_sender: MailSenderPort,
    ) -> None:
        self._campaigns = campaigns
        self._tracking = tracking_repo
        self._suppressions = suppressions
        self._mail = mail_sender

    async def import_excel(
        self,
        campaign_id: int,
        *,
        filename: str,
        content: bytes,
    ) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        parsed = parse_recipient_sheet(filename, content)
        suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
        stats = await self._tracking.import_recipients(
            campaign,
            parsed.valid_rows,
            suppressed_emails=suppressed_emails,
            suppressed_domains=suppressed_domains,
        )
        return {
            "campaign_id": campaign_id,
            "filename": filename,
            "detected_columns": parsed.detected_columns,
            "imported": stats["imported"],
            "skipped_duplicate": stats["skipped_duplicate"] + len(parsed.duplicate_emails),
            "blocked_suppressed": stats["blocked_suppressed"],
            "invalid_count": len(parsed.invalid_rows),
            "invalid_rows": parsed.invalid_rows[:25],
        }

    async def dispatch_campaign(
        self,
        campaign_id: int,
        *,
        actor: str,
        limit: int = 20,
        dry_run: bool = False,
    ) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        if not dry_run and campaign.state not in {"active", "draft", "pending_approval"}:
            raise ConflictError(f"Cannot dispatch emails while campaign is '{campaign.state}'.")

        effective_limit = min(limit, campaign.daily_limit)
        pending = await self._tracking.list_pending_dispatches(campaign, limit=effective_limit)
        suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
        sender: MailSenderPort = DryRunMailSenderAdapter() if dry_run else self._mail

        sent = 0
        failed = 0
        skipped_suppressed = 0
        results: list[dict] = []

        for item in pending:
            addr = normalize_email(item["recipient_address"])
            domain = normalize_domain(addr.partition("@")[2])
            if addr in suppressed_emails or (domain and domain in suppressed_domains):
                skipped_suppressed += 1
                results.append(
                    {"recipient_id": item["recipient_id"], "email": addr, "status": "suppressed"}
                )
                continue

            digest = hashlib.sha256(
                f"{item['subject']}\n{item['body_text']}".encode("utf-8")
            ).hexdigest()
            try:
                receipt = await sender.send(
                    recipient=addr,
                    subject=item["subject"],
                    body_text=item["body_text"],
                )
                await self._tracking.record_dispatch_result(
                    campaign_id=campaign_id,
                    recipient_id=item["recipient_id"],
                    message_id=item["message_id"],
                    recipient_address=addr,
                    step=item["step"],
                    approver=actor,
                    content_sha256=digest,
                    provider=receipt.provider,
                    provider_message_id=receipt.provider_message_id,
                    thread_id=receipt.thread_id,
                    rfc_message_id=receipt.rfc_message_id,
                    success=True,
                )
                sent += 1
                results.append(
                    {
                        "recipient_id": item["recipient_id"],
                        "email": addr,
                        "status": "sent",
                        "thread_id": receipt.thread_id,
                    }
                )
            except Exception as exc:
                await self._tracking.record_dispatch_result(
                    campaign_id=campaign_id,
                    recipient_id=item["recipient_id"],
                    message_id=item["message_id"],
                    recipient_address=addr,
                    step=item["step"],
                    approver=actor,
                    content_sha256=digest,
                    provider="gmail",
                    provider_message_id=None,
                    thread_id=None,
                    rfc_message_id=None,
                    success=False,
                    error_detail=str(exc),
                )
                failed += 1
                results.append(
                    {
                        "recipient_id": item["recipient_id"],
                        "email": addr,
                        "status": "failed",
                        "error": str(exc),
                    }
                )

        return {
            "campaign_id": campaign_id,
            "dry_run": dry_run,
            "attempted": len(pending),
            "sent": sent,
            "failed": failed,
            "skipped_suppressed": skipped_suppressed,
            "results": results,
        }

    async def sync_replies(self, campaign_id: int, *, days: int = 30) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        threads = await self._tracking.list_sent_threads(campaign_id)
        if not threads:
            return {"campaign_id": campaign_id, "threads_checked": 0, "new_reverts": 0, "auto_suppressed": 0}

        inbound = await self._mail.fetch_replies(set(threads.keys()), days=days)
        new_reverts = 0
        auto_suppressed = 0
        for msg in inbound:
            meta = threads.get(msg.thread_id)
            if not meta:
                continue
            await self._tracking.record_revert(
                campaign_id=campaign_id,
                recipient_id=meta["recipient_id"],
                audience=campaign.audience,
                reply_class=msg.reply_class,
                reply_text=msg.text,
                replied_at=msg.received_at,
            )
            new_reverts += 1
            if msg.reply_class in {"unsubscribe", "bounce"}:
                await self._suppressions.add_suppression(
                    scope="email",
                    value=meta["email"],
                    reason=f"Auto-suppressed on {msg.reply_class} revert",
                )
                auto_suppressed += 1

        return {
            "campaign_id": campaign_id,
            "threads_checked": len(threads),
            "new_reverts": new_reverts,
            "auto_suppressed": auto_suppressed,
        }

    async def record_manual_revert(
        self,
        campaign_id: int,
        *,
        recipient_id: int,
        reply_text: str,
        reply_class: str | None = None,
    ) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        resolved_class = reply_class or classify_revert_text(reply_text)
        await self._tracking.record_revert(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            audience=campaign.audience,
            reply_class=resolved_class,
            reply_text=reply_text,
            replied_at=datetime.utcnow(),
        )
        return {"campaign_id": campaign_id, "recipient_id": recipient_id, "reply_class": resolved_class}

    async def get_analytics(self, campaign_id: int) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        emails: list[EmailTrackingRecord] = await self._tracking.list_tracking_records(campaign_id)

        total = len(emails)
        sent_rows = [e for e in emails if e.status in {"sent", "reverted"}]
        reverted_rows = [e for e in emails if e.reverted]
        queued_rows = [e for e in emails if e.status == "queued"]
        failed_rows = [e for e in emails if e.status == "failed"]
        suppressed_rows = [e for e in emails if e.status == "suppressed"]

        sent_count = len(sent_rows)
        reverted_count = len(reverted_rows)
        reply_rate = round((reverted_count / sent_count) * 100.0, 1) if sent_count > 0 else 0.0

        reply_counts = Counter((e.reply_class or "other") for e in reverted_rows)
        daily: dict[str, dict[str, int]] = defaultdict(lambda: {"sent": 0, "reverted": 0, "failed": 0})
        for e in emails:
            if e.sent_at:
                day = e.sent_at.strftime("%Y-%m-%d")
                if e.status == "failed":
                    daily[day]["failed"] += 1
                else:
                    daily[day]["sent"] += 1
            if e.reverted and (e.replied_at or e.sent_at):
                day = (e.replied_at or e.sent_at).strftime("%Y-%m-%d")  # type: ignore[union-attr]
                daily[day]["reverted"] += 1

        daily_series = [
            {"date": d, "sent": vals["sent"], "reverted": vals["reverted"], "failed": vals["failed"]}
            for d, vals in sorted(daily.items())
        ]
        funnel = [
            {"stage": "Imported", "count": total},
            {"stage": "Sent", "count": sent_count},
            {"stage": "Reverted", "count": reverted_count},
            {"stage": "Interested", "count": reply_counts.get("interested", 0)},
        ]
        reply_breakdown = [
            {"name": k.replace("_", " ").title(), "count": v}
            for k, v in reply_counts.most_common()
        ]

        return {
            "campaign_id": campaign_id,
            "campaign_name": campaign.name,
            "state": campaign.state,
            "summary": {
                "total_recipients": total,
                "sent": sent_count,
                "queued": len(queued_rows),
                "failed": len(failed_rows),
                "suppressed": len(suppressed_rows),
                "reverted": reverted_count,
                "reply_rate_pct": reply_rate,
                "interested": reply_counts.get("interested", 0),
                "bounced": reply_counts.get("bounce", 0),
                "unsubscribed": reply_counts.get("unsubscribe", 0),
            },
            "daily_series": daily_series,
            "funnel": funnel,
            "reply_breakdown": reply_breakdown,
            "emails": emails,
        }

    async def import_parsed_rows(
        self,
        campaign_id: int,
        rows: list[ParsedRecipientRow],
    ) -> dict[str, int]:
        campaign = await self._campaigns.get_campaign(campaign_id)
        suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
        return await self._tracking.import_recipients(
            campaign,
            rows,
            suppressed_emails=suppressed_emails,
            suppressed_domains=suppressed_domains,
        )

    async def list_tracking_records(self, campaign_id: int) -> list[EmailTrackingRecord]:
        await self._campaigns.get_campaign(campaign_id)
        return await self._tracking.list_tracking_records(campaign_id)

    async def update_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        subject: str,
        body_text: str,
        written_by: str,
        problem: str | None = None,
    ) -> None:
        ok = await self._tracking.update_recipient_email(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            subject=subject,
            body_text=body_text,
            written_by=written_by,
            problem=problem,
        )
        if not ok:
            raise NotFoundError(f"Recipient {recipient_id} not found in campaign {campaign_id}.")
