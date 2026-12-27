"""Fx-style Dependency Injection container for apps/agent_service."""

from __future__ import annotations

from dataclasses import dataclass

from apps.agent_service.characters.registry import CharacterRegistry
from apps.agent_service.guardrails.outreach_rules import OutreachOutputGuardrails
from apps.agent_service.ports.llm import LLMProviderPort
from apps.agent_service.providers.llm_adapters import DynamicEnvLLMProvider
from apps.agent_service.providers.manager import LLMProviderManager
from apps.agent_service.workflows.discovery_service import ProspectDiscoveryService, WebFetcherPort
from apps.agent_service.workflows.outreach_service import OutreachAgentService


@dataclass
class AgentServiceContainer:
    llm: LLMProviderPort
    llm_manager: LLMProviderManager
    guardrails: OutreachOutputGuardrails
    characters: CharacterRegistry
    outreach_service: OutreachAgentService
    discovery_service: ProspectDiscoveryService


def build_agent_container(
    *,
    llm: LLMProviderPort | None = None,
    llm_manager: LLMProviderManager | None = None,
    guardrails: OutreachOutputGuardrails | None = None,
    characters: CharacterRegistry | None = None,
    fetcher: WebFetcherPort | None = None,
) -> AgentServiceContainer:
    resolved_manager = llm_manager or LLMProviderManager()
    resolved_llm = llm or DynamicEnvLLMProvider(manager=resolved_manager)
    resolved_guardrails = guardrails or OutreachOutputGuardrails()
    resolved_characters = characters or CharacterRegistry()
    outreach = OutreachAgentService(
        llm=resolved_llm,
        guardrails=resolved_guardrails,
        characters=resolved_characters,
    )
    discovery = ProspectDiscoveryService(fetcher=fetcher)
    return AgentServiceContainer(
        llm=resolved_llm,
        llm_manager=resolved_manager,
        guardrails=resolved_guardrails,
        characters=resolved_characters,
        outreach_service=outreach,
        discovery_service=discovery,
    )
