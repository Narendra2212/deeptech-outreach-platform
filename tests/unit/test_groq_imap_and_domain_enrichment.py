"""Unit tests for Groq, xAI Grok, GoDaddy IMAP reply sync, and email-domain enrichment."""

from __future__ import annotations

import pytest

from apps.agent_service.providers.manager import LLMProviderManager
from packages.contracts.outreach import (
    CompanyFactDTO,
    JellySignalDTO,
    ScrapeDiscoverResponse,
    ScrapedProspectDTO,
)
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.domain import (
    CampaignEntity,
    CampaignStepVO,
    EmailTrackingRecord,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)
from src.platform.providers.mail.dryrun_provider import DryRunChannelProvider
from src.platform.providers.mail.smtp_provider import SmtpChannelProvider


def test_groq_and_xai_grok_registered_and_resolvable(monkeypatch):
    for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "OPENAI_API_KEY", "LLM_PROVIDER", "HIDDEN_LLM_PROVIDERS"):
        monkeypatch.delenv(key, raising=False)

    mgr = LLMProviderManager()
    ids = [p["identifier"] for p in mgr.list_providers()]
    assert "groq" in ids
    assert "grok" in ids

    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_123")
    active = mgr.resolve_active()
    assert active.identifier == "groq"
    assert active.free_tier_supported is True

    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.setenv("XAI_API_KEY", "xai_test_123")
    active = mgr.resolve_active()
    assert active.identifier == "grok"


def test_smtp_provider_supports_reply_sync_tracks_imap_host(monkeypatch):
    monkeypatch.delenv("IMAP_HOST", raising=False)
    assert SmtpChannelProvider().supports_reply_sync is False
    assert SmtpChannelProvider.describe_metadata()["supports_reply_sync"] is False

    monkeypatch.setenv("IMAP_HOST", "imap.secureserver.net")
    assert SmtpChannelProvider().supports_reply_sync is True
    assert SmtpChannelProvider.describe_metadata()["supports_reply_sync"] is True


@pytest.mark.asyncio
async def test_enrich_recipient_domains_skips_freemail_and_saves_website_facts():
    campaign = CampaignEntity(
        id=1,
        name="Seed VCs",
        audience="investors",
        sender_name="Rudresh",
        created_by="founder@aerora.in",
        steps=[CampaignStepVO(1, 0, "Hi", "Body")],
    )
    records = [
        EmailTrackingRecord(
            recipient_id=10,
            message_id=100,
            full_name="Partner One",
            email="partner@specialeinvest.com",
            organization="Speciale Invest",
            role="Partner",
            step=1,
            subject="Hi",
            body_preview="Body",
            note="Excel row",
        ),
        EmailTrackingRecord(
            recipient_id=11,
            message_id=101,
            full_name="Angel Gmail",
            email="angel@gmail.com",
            organization="Angel",
            role="Angel",
            step=1,
            subject="Hi",
            body_preview="Body",
        ),
    ]

    class _CampRepo:
        async def get_by_id(self, cid):
            return campaign if cid == 1 else None

    class _TrackRepo:
        def __init__(self):
            self.updated_notes: dict[int, str] = {}

        async def list_tracking_records(self, cid):
            return records

        async def update_recipient_note(self, *, campaign_id, recipient_id, note, note_by):
            self.updated_notes[recipient_id] = note
            return True

    class _FakeAgent:
        async def discover_prospects(self, req):
            assert req.seed_urls == ["https://specialeinvest.com"]
            return ScrapeDiscoverResponse(
                trace_id=req.trace_id,
                query=req.query,
                sites_scanned=1,
                prospects=[
                    ScrapedProspectDTO(
                        organization="Speciale Invest",
                        full_name="Speciale Team",
                        email="pitch@specialeinvest.com",
                        website="https://specialeinvest.com",
                        facts=[
                            CompanyFactDTO(
                                quote="We back deep-tech founders in space, robotics, and aerospace.",
                                url="https://specialeinvest.com",
                            )
                        ],
                    )
                ],
                jelly=JellySignalDTO(character="atlas", expression="proud", message="Done"),
            )

    track_repo = _TrackRepo()
    ctrl = CampaignController(
        campaigns=CampaignService(_CampRepo()),  # type: ignore[arg-type]
        tracking=CampaignTrackingService(
            campaigns=CampaignService(_CampRepo()),  # type: ignore[arg-type]
            tracking_repo=track_repo,  # type: ignore[arg-type]
            suppressions=SuppressionService(None),  # type: ignore[arg-type]
            mail_sender=DryRunChannelProvider(),
        ),
        suppressions=SuppressionService(None),  # type: ignore[arg-type]
        policies=SendingPolicyService(None),  # type: ignore[arg-type]
        agent_client=_FakeAgent(),  # type: ignore[arg-type]
        guards=AgentGuardrailPipeline(),
    )
    actor = ActorContext(
        actor_id="founder@aerora.in",
        kind="human",
        permissions=frozenset({"fundraising.read", "fundraising.write"}),
    )

    res = await ctrl.enrich_recipient_domains(1, actor=actor)
    assert res["domains_scanned"] == 1
    assert res["recipients_enriched"] == 1
    assert res["skipped_freemail"] == 1
    assert "deep-tech founders" in track_repo.updated_notes[10]
    assert "Excel row" in track_repo.updated_notes[10]
