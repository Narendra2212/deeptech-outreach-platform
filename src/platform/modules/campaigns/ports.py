"""Segregated Ports (Interfaces) for the Campaigns bounded context (ISP + DIP)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from src.platform.modules.campaigns.domain import (
    AudienceType,
    CampaignEntity,
    DispatchJobEntity,
    EmailTrackingRecord,
    SendingPolicyEntity,
    SuppressionEntity,
)
from src.platform.utils.excel_parser import ParsedRecipientRow


class CampaignTrackingRepositoryPort(Protocol):
    """Segregated port for Excel recipient ingestion, per-email dispatch ledger, and revert tracking."""

    async def import_recipients(
        self,
        campaign: CampaignEntity,
        rows: list[ParsedRecipientRow],
        *,
        suppressed_emails: set[str],
        suppressed_domains: set[str],
    ) -> dict[str, int]: ...

    async def list_pending_dispatches(
        self,
        campaign: CampaignEntity,
        *,
        limit: int,
    ) -> list[dict]: ...

    async def approve_campaign_messages(
        self,
        campaign_id: int,
        *,
        approver: str,
    ) -> int: ...

    async def approve_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        approver: str,
    ) -> dict | None: ...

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
    ) -> int | None: ...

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
    ) -> None: ...

    async def stage_next_steps(
        self,
        campaign: CampaignEntity,
        *,
        now: datetime | None = None,
    ) -> int: ...

    async def count_sent_today(self, campaign_id: int | None = None) -> int: ...

    async def is_suppressed(self, email: str) -> bool: ...

    async def last_sent_within_days(
        self, email: str, *, days: int
    ) -> datetime | None: ...

    async def list_sent_history(
        self,
        *,
        search: str | None = None,
        status: str | None = None,
        days: int | None = None,
        limit: int = 200,
    ) -> list[dict]: ...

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
    ) -> None: ...

    async def list_sent_threads(self, campaign_id: int) -> dict[str, dict]: ...

    async def record_revert(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        audience: AudienceType,
        reply_class: str,
        reply_text: str,
        replied_at,
    ) -> None: ...

    async def list_tracking_records(self, campaign_id: int) -> list[EmailTrackingRecord]: ...

    async def update_recipient_email(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        subject: str,
        body_text: str,
        written_by: str,
        problem: str | None = None,
    ) -> bool: ...

    async def update_recipient_note(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
        note: str,
        note_by: str,
    ) -> bool: ...

    async def delete_recipient(
        self,
        *,
        campaign_id: int,
        recipient_id: int,
    ) -> Literal["deleted", "not_found", "already_sent"]: ...

    async def clear_unsent_recipients(
        self,
        *,
        campaign_id: int,
    ) -> dict[str, int]: ...


class CampaignRepositoryPort(Protocol):
    async def list_campaigns(
        self,
        *,
        audiences: list[AudienceType] | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor: int | None = None,
    ) -> tuple[list[CampaignEntity], int]: ...

    async def get_by_id(self, campaign_id: int) -> CampaignEntity | None: ...

    async def save(self, entity: CampaignEntity) -> CampaignEntity: ...

    async def save_recipient_drafts(
        self,
        campaign_id: int,
        drafts_by_recipient: dict[int, list[dict]],
        *,
        written_by: str,
    ) -> int: ...


class SuppressionRepositoryPort(Protocol):
    async def list_active(self, *, limit: int = 500) -> list[SuppressionEntity]: ...

    async def get_active_sets(self) -> tuple[set[str], set[str]]:
        """Returns (suppressed_emails, suppressed_domains)."""
        ...

    async def add(self, entity: SuppressionEntity) -> SuppressionEntity: ...

    async def lift(self, suppression_id: int, *, reason: str, actor: str) -> SuppressionEntity | None: ...


class SendingPolicyRepositoryPort(Protocol):
    async def list_all(self) -> list[SendingPolicyEntity]: ...

    async def get_by_area(self, area: str) -> SendingPolicyEntity | None: ...

    async def upsert(self, entity: SendingPolicyEntity) -> SendingPolicyEntity: ...


class DispatchJobRepositoryPort(Protocol):
    async def enqueue_dispatch_job(
        self,
        *,
        campaign_id: int,
        requested_by: str,
        limit: int,
        dry_run: bool,
        idempotency_key: str | None = None,
    ) -> tuple[DispatchJobEntity, str]: ...

    async def get_dispatch_job(
        self, campaign_id: int, job_id: int
    ) -> DispatchJobEntity | None: ...

    async def list_dispatch_jobs(
        self, campaign_id: int, *, limit: int = 20
    ) -> list[DispatchJobEntity]: ...

    async def update_dispatch_job(self, job: DispatchJobEntity) -> None: ...
