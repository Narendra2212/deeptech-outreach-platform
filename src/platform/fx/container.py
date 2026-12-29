"""Fx-style Dependency Injection container for the core platform.

Centralizes construction & lifecycle of shared singletons (guardrails, agent client,
Postiz-style MailChannelManager) and request-scoped modules
(Repository -> Service -> Controller).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from src.platform.clients.agent_client import (
    HttpAgentServiceClient,
    InProcessAgentAdapter,
    OutreachAgentPort,
)
from src.platform.clients.mail_sender import MailSenderPort
from src.platform.guardrails.pipeline import AgentGuardrailPipeline
from src.platform.providers.mail.manager import MailChannelManager


@dataclass
class PlatformContainer:
    guardrails: AgentGuardrailPipeline
    agent_client: OutreachAgentPort
    mail_sender: MailSenderPort | None = None
    mail_manager: MailChannelManager = field(default_factory=MailChannelManager)

    def resolve_mail_sender(self) -> MailSenderPort:
        """Resolve active mail channel dynamically unless an explicit fake was injected."""
        if self.mail_sender is not None:
            return self.mail_sender
        return self.mail_manager.resolve_default(prefer_live=True)

    def campaign_controller(self, session: AsyncSession):
        from src.platform.modules.campaigns.module import build_campaign_controller

        return build_campaign_controller(
            session=session,
            guardrails=self.guardrails,
            agent_client=self.agent_client,
            mail_sender=self.resolve_mail_sender(),
        )


def build_platform_container(
    *,
    guardrails: AgentGuardrailPipeline | None = None,
    agent_client: OutreachAgentPort | None = None,
    mail_sender: MailSenderPort | None = None,
    mail_manager: MailChannelManager | None = None,
) -> PlatformContainer:
    resolved_guardrails = guardrails or AgentGuardrailPipeline(
        daily_token_limit=int(os.getenv("OUTREACH_TOKENS_A_DAY", "500000")),
    )
    if agent_client is None:
        agent_url = os.getenv("AGENT_SERVICE_URL", "").strip()
        if agent_url:
            agent_client = HttpAgentServiceClient(
                base_url=agent_url,
                service_token=os.getenv("AGENT_SERVICE_TOKEN", ""),
            )
        else:
            agent_client = InProcessAgentAdapter()

    resolved_mail_manager = mail_manager or MailChannelManager()

    return PlatformContainer(
        guardrails=resolved_guardrails,
        agent_client=agent_client,
        mail_sender=mail_sender,
        mail_manager=resolved_mail_manager,
    )
