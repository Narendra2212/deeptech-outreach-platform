"""Application Services / Use Cases for Email Campaigns (SRP + DIP).

Dependency rule:
- Depends ONLY on domain.py and ports.py (abstract interfaces).
- ZERO SQLAlchemy, ZERO FastAPI, ZERO HTTP imports.
- 100% unit-testable with in-memory repositories (no DB required).
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime

from src.config.settings import get_settings
from src.outreach.replies import footer as unsubscribe_footer
from src.outreach.replies import unsubscribe_link
from src.outreach.sending import in_working_hours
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
    DispatchJobEntity,
    EmailTrackingRecord,
    SendingModeType,
    SendingPolicyEntity,
    SuppressionEntity,
    content_sha256,
)
from src.platform.modules.campaigns.ports import (
    CampaignRepositoryPort,
    CampaignTrackingRepositoryPort,
    DispatchJobRepositoryPort,
    SendingPolicyRepositoryPort,
    SuppressionRepositoryPort,
)
from src.platform.providers.mail.base import MailAmbiguousError, MailPreDispatchError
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
        cursor: int | None = None,
    ) -> tuple[list[CampaignEntity], int]:
        if cursor is not None:
            return await self._repo.list_campaigns(
                audiences=audiences, limit=limit, offset=offset, cursor=cursor
            )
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

    async def get_by_area(self, area: str) -> SendingPolicyEntity | None:
        return await self._repo.get_by_area(area)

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
        dispatch_jobs: DispatchJobRepositoryPort | None = None,
        policies: SendingPolicyService | None = None,
    ) -> None:
        self._campaigns = campaigns
        self._tracking = tracking_repo
        self._suppressions = suppressions
        self._mail = mail_sender
        self._dispatch_jobs = dispatch_jobs
        self._policies = policies

    async def approve_campaign_messages(self, campaign_id: int, *, approver: str) -> int:
        if hasattr(self._tracking, "approve_campaign_messages"):
            return await self._tracking.approve_campaign_messages(campaign_id, approver=approver)
        return 0

    async def approve_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        approver: str,
    ) -> dict:
        await self._campaigns.get_campaign(campaign_id)
        if not hasattr(self._tracking, "approve_recipient_email"):
            raise ConflictError("Single-recipient approval is not supported by this repository.")
        res = await self._tracking.approve_recipient_email(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
            approver=approver,
        )
        if res is None:
            raise NotFoundError(
                f"No unsent draft found for recipient {recipient_id} in campaign {campaign_id}."
            )
        return {
            "campaign_id": campaign_id,
            "recipient_id": recipient_id,
            "approved": True,
            "approved_by": res["approved_by"],
            "approved_at": res["approved_at"],
        }

    async def enqueue_dispatch(
        self,
        campaign_id: int,
        *,
        actor: str,
        limit: int = 20,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> tuple[DispatchJobEntity, str]:
        campaign = await self._campaigns.get_campaign(campaign_id)
        campaign.assert_dispatchable(dry_run=dry_run)
        if not dry_run and self._policies is not None:
            policy = await self._policies.get_by_area(campaign.area)
            if policy is not None and policy.mode == "draft_only":
                raise ConflictError(
                    f"Sending mode for '{campaign.area}' is 'draft_only'. Switch to 'approval' or 'controlled' to send."
                )
        if self._dispatch_jobs is None:
            raise ConflictError("Async dispatch job repository is not configured.")
        return await self._dispatch_jobs.enqueue_dispatch_job(
            campaign_id=campaign_id,
            requested_by=actor,
            limit=min(limit, campaign.daily_limit),
            dry_run=dry_run,
            idempotency_key=idempotency_key,
        )

    async def get_dispatch_job(self, campaign_id: int, job_id: int) -> DispatchJobEntity:
        await self._campaigns.get_campaign(campaign_id)
        if self._dispatch_jobs is None:
            raise NotFoundError(f"Dispatch job {job_id} not found.")
        job = await self._dispatch_jobs.get_dispatch_job(campaign_id, job_id)
        if job is None:
            raise NotFoundError(f"Dispatch job {job_id} not found for campaign {campaign_id}.")
        return job

    async def list_dispatch_jobs(
        self, campaign_id: int, *, limit: int = 20
    ) -> list[DispatchJobEntity]:
        await self._campaigns.get_campaign(campaign_id)
        if self._dispatch_jobs is None:
            return []
        return await self._dispatch_jobs.list_dispatch_jobs(campaign_id, limit=limit)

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
        respect_working_hours: bool = False,
        before_send_commit: Callable[[], Awaitable[None]] | None = None,
    ) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        campaign.assert_dispatchable(dry_run=dry_run)

        settings = get_settings()
        if not dry_run:
            if respect_working_hours and not in_working_hours(settings.company_timezone):
                return {
                    "campaign_id": campaign_id,
                    "dry_run": False,
                    "provider": getattr(self._mail, "identifier", "mail"),
                    "attempted": 0,
                    "sent": 0,
                    "failed": 0,
                    "ambiguous": 0,
                    "skipped_suppressed": 0,
                    "results": [],
                    "note": "Outside working hours",
                }
            if self._policies is not None:
                policy = await self._policies.get_by_area(campaign.area)
                if policy is not None and policy.mode == "draft_only":
                    raise ConflictError(
                        f"Sending mode for '{campaign.area}' is 'draft_only'."
                    )
            # Stage any due follow-up sequence steps before selecting pending sends.
            if hasattr(self._tracking, "stage_next_steps"):
                await self._tracking.stage_next_steps(campaign)

        remaining_campaign_quota = campaign.daily_limit
        if not dry_run and hasattr(self._tracking, "count_sent_today"):
            sent_today = await self._tracking.count_sent_today(campaign_id)
            remaining_campaign_quota = max(0, campaign.daily_limit - sent_today)
            global_sent_today = await self._tracking.count_sent_today(None)
            remaining_global = max(0, settings.outreach_daily_limit - global_sent_today)
            remaining_campaign_quota = min(remaining_campaign_quota, remaining_global)

        effective_limit = min(limit, remaining_campaign_quota)
        sender: MailSenderPort = DryRunMailSenderAdapter() if dry_run else self._mail
        provider_id = getattr(sender, "identifier", "gmail_dry_run" if dry_run else "mail")

        if effective_limit <= 0:
            return {
                "campaign_id": campaign_id,
                "dry_run": dry_run,
                "provider": provider_id,
                "attempted": 0,
                "sent": 0,
                "failed": 0,
                "ambiguous": 0,
                "skipped_suppressed": 0,
                "results": [],
            }

        pending = await self._tracking.list_pending_dispatches(campaign, limit=effective_limit)
        suppressed_emails, suppressed_domains = await self._suppressions.get_active_sets()
        use_reserve_ledger = (
            not dry_run
            and hasattr(self._tracking, "reserve_dispatch")
            and hasattr(self._tracking, "complete_dispatch")
        )

        sent = 0
        failed = 0
        ambiguous = 0
        skipped_suppressed = 0
        results: list[dict] = []

        for item in pending:
            addr = normalize_email(item["recipient_address"])
            domain = normalize_domain(addr.partition("@")[2])
            is_blocked = addr in suppressed_emails or (domain and domain in suppressed_domains)
            if not is_blocked and hasattr(self._tracking, "is_suppressed"):
                is_blocked = await self._tracking.is_suppressed(addr)
            if is_blocked:
                skipped_suppressed += 1
                results.append(
                    {"recipient_id": item["recipient_id"], "email": addr, "status": "suppressed"}
                )
                continue

            # Cross-campaign cooldown guardrail: never email the same address again within N days.
            cooldown_days = getattr(settings, "outreach_cooldown_days", 7)
            if not dry_run and cooldown_days > 0 and hasattr(self._tracking, "last_sent_within_days"):
                recent_ts = await self._tracking.last_sent_within_days(addr, days=cooldown_days)
                if recent_ts is not None:
                    skipped_suppressed += 1
                    results.append(
                        {
                            "recipient_id": item["recipient_id"],
                            "email": addr,
                            "status": "cooldown_blocked",
                            "last_sent_at": recent_ts.isoformat(),
                            "cooldown_days": cooldown_days,
                        }
                    )
                    continue

            digest = content_sha256(item["subject"], item["body_text"])
            unsub_url = unsubscribe_link(addr, settings)
            body_with_footer = item["body_text"]
            if not dry_run and "STOP" not in body_with_footer and "unsubscribe" not in body_with_footer.lower():
                body_with_footer = f"{body_with_footer.rstrip()}\n\n--\n{unsubscribe_footer(addr, settings)}"

            ledger_id: int | None = None
            if use_reserve_ledger:
                ledger_id = await self._tracking.reserve_dispatch(
                    campaign_id=campaign_id,
                    recipient_id=item["recipient_id"],
                    message_id=item["message_id"],
                    recipient_address=addr,
                    step=item["step"],
                    content_sha256=digest,
                    provider=provider_id,
                )
                if ledger_id is None:
                    results.append(
                        {
                            "recipient_id": item["recipient_id"],
                            "email": addr,
                            "status": "skipped_unapproved_or_reserved",
                        }
                    )
                    continue
                # Commit reservation BEFORE calling the external mail provider.
                if before_send_commit is not None:
                    await before_send_commit()

            try:
                receipt = await sender.send(
                    recipient=addr,
                    subject=item["subject"],
                    body_text=body_with_footer,
                    unsubscribe_url=unsub_url,
                )
                if use_reserve_ledger and ledger_id is not None:
                    await self._tracking.complete_dispatch(
                        ledger_id,
                        status="sent",
                        provider_message_id=receipt.provider_message_id,
                        thread_id=receipt.thread_id,
                        rfc_message_id=receipt.rfc_message_id,
                    )
                else:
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
                        "provider": receipt.provider,
                        "thread_id": receipt.thread_id,
                    }
                )
            except MailAmbiguousError as exc:
                if use_reserve_ledger and ledger_id is not None:
                    await self._tracking.complete_dispatch(
                        ledger_id,
                        status="ambiguous",
                        error_code="ambiguous_send",
                        error_detail=str(exc),
                    )
                ambiguous += 1
                results.append(
                    {
                        "recipient_id": item["recipient_id"],
                        "email": addr,
                        "status": "ambiguous",
                        "error": str(exc),
                    }
                )
            except MailPreDispatchError as exc:
                if use_reserve_ledger and ledger_id is not None:
                    await self._tracking.complete_dispatch(
                        ledger_id,
                        status="failed_safe",
                        error_code="failed_pre_dispatch",
                        error_detail=str(exc),
                    )
                else:
                    await self._tracking.record_dispatch_result(
                        campaign_id=campaign_id,
                        recipient_id=item["recipient_id"],
                        message_id=item["message_id"],
                        recipient_address=addr,
                        step=item["step"],
                        approver=actor,
                        content_sha256=digest,
                        provider=provider_id,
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
            except Exception as exc:  # noqa: BLE001 - unknown post-reserve error MUST be AMBIGUOUS
                if use_reserve_ledger and ledger_id is not None:
                    await self._tracking.complete_dispatch(
                        ledger_id,
                        status="ambiguous",
                        error_code="unknown_post_reserve_error",
                        error_detail=str(exc),
                    )
                    ambiguous += 1
                    results.append(
                        {
                            "recipient_id": item["recipient_id"],
                            "email": addr,
                            "status": "ambiguous",
                            "error": str(exc),
                        }
                    )
                else:
                    await self._tracking.record_dispatch_result(
                        campaign_id=campaign_id,
                        recipient_id=item["recipient_id"],
                        message_id=item["message_id"],
                        recipient_address=addr,
                        step=item["step"],
                        approver=actor,
                        content_sha256=digest,
                        provider=provider_id,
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
            "provider": provider_id,
            "attempted": len(pending),
            "sent": sent,
            "failed": failed,
            "ambiguous": ambiguous,
            "skipped_suppressed": skipped_suppressed,
            "results": results,
        }

    async def list_sent_history(
        self,
        *,
        search: str | None = None,
        status: str | None = None,
        days: int | None = None,
        limit: int = 200,
    ) -> dict:
        settings = get_settings()
        items = (
            await self._tracking.list_sent_history(
                search=search, status=status, days=days, limit=limit
            )
            if hasattr(self._tracking, "list_sent_history")
            else []
        )
        return {
            "cooldown_days": getattr(settings, "outreach_cooldown_days", 7),
            "total": len(items),
            "items": items,
        }

    async def send_test_email(
        self,
        campaign_id: int,
        *,
        recipient_id: int,
    ) -> dict:
        from src.integrations.mail_client import configured_sender_address

        await self._campaigns.get_campaign(campaign_id)
        records = await self._tracking.list_tracking_records(campaign_id)
        target = next((r for r in records if r.recipient_id == recipient_id), None)
        if target is None:
            raise NotFoundError(f"Recipient {recipient_id} not found in campaign {campaign_id}.")
        sender_addr = configured_sender_address()
        if not sender_addr:
            raise ConflictError(
                "No outbound email is configured. Configure Gmail OAuth or SMTP in Settings first."
            )
        receipt = await self._mail.send(
            recipient=sender_addr,
            subject=f"[TEST] {target.subject}",
            body_text=target.body_text or target.body_preview,
        )
        return {
            "campaign_id": campaign_id,
            "sent_to": sender_addr,
            "provider": receipt.provider,
        }

    async def sync_replies(self, campaign_id: int, *, days: int = 30) -> dict:
        campaign = await self._campaigns.get_campaign(campaign_id)
        provider_id = getattr(self._mail, "identifier", "mail")
        if not getattr(self._mail, "supports_reply_sync", True):
            return {
                "campaign_id": campaign_id,
                "supported": False,
                "provider": provider_id,
                "reason": (
                    f"Channel '{provider_id}' does not support automatic reply sync. "
                    "Use Gmail OAuth (with gmail.readonly) or record replies manually."
                ),
                "threads_checked": 0,
                "new_reverts": 0,
                "auto_suppressed": 0,
            }

        threads = await self._tracking.list_sent_threads(campaign_id)
        if not threads:
            return {
                "campaign_id": campaign_id,
                "supported": True,
                "provider": provider_id,
                "reason": None,
                "threads_checked": 0,
                "new_reverts": 0,
                "auto_suppressed": 0,
            }

        inbound = await self._mail.fetch_replies(set(threads.keys()), days=days)
        new_reverts = 0
        auto_suppressed = 0
        seen_ids: set[str] = set()
        for msg in inbound:
            if msg.provider_message_id in seen_ids:
                continue
            seen_ids.add(msg.provider_message_id)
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
            "supported": True,
            "provider": provider_id,
            "reason": None,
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
        approved_ready_count = sum(1 for e in queued_rows if e.is_approved)
        pending_approval_count = sum(1 for e in queued_rows if not e.is_approved)
        failed_rows = [e for e in emails if e.status == "failed"]
        ambiguous_rows = [e for e in emails if e.status == "ambiguous"]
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
                "approved_ready": approved_ready_count,
                "pending_approval": pending_approval_count,
                "failed": len(failed_rows),
                "ambiguous": len(ambiguous_rows),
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

    async def delete_recipient(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
    ) -> dict:
        await self._campaigns.get_campaign(campaign_id)
        outcome = await self._tracking.delete_recipient(
            campaign_id=campaign_id,
            recipient_id=recipient_id,
        )
        if outcome == "not_found":
            raise NotFoundError(
                f"Recipient {recipient_id} not found in campaign {campaign_id}."
            )
        if outcome == "already_sent":
            raise ConflictError(
                "Cannot delete a recipient that already has a sent, in-flight, or ambiguous email in send_ledger."
            )
        return {
            "campaign_id": campaign_id,
            "recipient_id": recipient_id,
            "deleted": True,
        }

    async def clear_unsent_recipients(
        self,
        *,
        campaign_id: int,
    ) -> dict:
        await self._campaigns.get_campaign(campaign_id)
        counts = await self._tracking.clear_unsent_recipients(campaign_id=campaign_id)
        return {
            "campaign_id": campaign_id,
            "deleted": counts["deleted"],
            "kept_sent": counts["kept_sent"],
        }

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

    async def update_recipient_note(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        note: str,
        note_by: str,
    ) -> bool:
        if hasattr(self._tracking, "update_recipient_note"):
            return await self._tracking.update_recipient_note(
                campaign_id=campaign_id,
                recipient_id=recipient_id,
                note=note,
                note_by=note_by,
            )
        return False
