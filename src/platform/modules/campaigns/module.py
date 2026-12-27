"""Fx module provider wiring Repository -> Service -> Controller for Email Campaigns."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from src.platform.clients.agent_client import OutreachAgentPort
from src.platform.clients.mail_sender import MailSenderPort
from src.platform.guardrails.pipeline import AgentGuardrailPipeline
from src.platform.modules.campaigns.controller import CampaignController
from src.platform.modules.campaigns.repository import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemySendingPolicyRepository,
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.service import (
    CampaignService,
    CampaignTrackingService,
    SendingPolicyService,
    SuppressionService,
)


def build_campaign_controller(
    *,
    session: AsyncSession,
    guardrails: AgentGuardrailPipeline,
    agent_client: OutreachAgentPort,
    mail_sender: MailSenderPort,
) -> CampaignController:
    campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
    suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
    tracking = CampaignTrackingService(
        campaigns=campaigns,
        tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
        suppressions=suppressions,
        mail_sender=mail_sender,
    )
    return CampaignController(
        campaigns=campaigns,
        tracking=tracking,
        suppressions=suppressions,
        policies=SendingPolicyService(SqlAlchemySendingPolicyRepository(session)),
        agent_client=agent_client,
        guards=guardrails,
    )
