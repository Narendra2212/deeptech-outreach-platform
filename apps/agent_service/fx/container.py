"""Fx-style Dependency Injection container for apps/agent_service."""

from __future__ import annotations

from dataclasses import dataclass
import os

from apps.agent_service.characters.registry import CharacterRegistry
from apps.agent_service.guardrails.outreach_rules import OutreachOutputGuardrails
from apps.agent_service.orchestrator.engine import AgentOrchestrator
from apps.agent_service.ports.llm import LLMProviderPort
from apps.agent_service.providers.llm_adapters import DynamicEnvLLMProvider
from apps.agent_service.providers.manager import LLMProviderManager
from apps.agent_service.tools.base import PlatformBridgePort
from apps.agent_service.tools.local_tools import CheckDraftGuardrailsTool, WebScrapeVCTool
from apps.agent_service.tools.manager import ToolManager
from apps.agent_service.tools.platform_tools import HttpPlatformBridge
from apps.agent_service.workflows.discovery_service import ProspectDiscoveryService, WebFetcherPort
from apps.agent_service.workflows.outreach_service import OutreachAgentService
from packages.skills.loader import SkillManager, get_skill_manager


@dataclass
class AgentServiceContainer:
    llm: LLMProviderPort
    llm_manager: LLMProviderManager
    guardrails: OutreachOutputGuardrails
    characters: CharacterRegistry
    skills: SkillManager
    tools: ToolManager
    orchestrator: AgentOrchestrator
    outreach_service: OutreachAgentService
    discovery_service: ProspectDiscoveryService


def build_agent_container(
    *,
    llm: LLMProviderPort | None = None,
    llm_manager: LLMProviderManager | None = None,
    guardrails: OutreachOutputGuardrails | None = None,
    characters: CharacterRegistry | None = None,
    skills: SkillManager | None = None,
    tools: ToolManager | None = None,
    fetcher: WebFetcherPort | None = None,
    platform_bridge: PlatformBridgePort | None = None,
) -> AgentServiceContainer:
    resolved_manager = llm_manager or LLMProviderManager()
    resolved_llm = llm or DynamicEnvLLMProvider(manager=resolved_manager)
    resolved_guardrails = guardrails or OutreachOutputGuardrails()
    resolved_characters = characters or CharacterRegistry()
    resolved_skills = skills or get_skill_manager()

    discovery = ProspectDiscoveryService(fetcher=fetcher)
    outreach = OutreachAgentService(
        llm=resolved_llm,
        guardrails=resolved_guardrails,
        characters=resolved_characters,
    )

    resolved_tools = tools or ToolManager(
        overrides={
            "web_scrape_vc": WebScrapeVCTool(discovery=discovery),
            "check_draft_guardrails": CheckDraftGuardrailsTool(guardrails=resolved_guardrails),
        }
    )

    resolved_bridge = platform_bridge
    if resolved_bridge is None:
        core_api_url = os.getenv("CORE_API_URL", "").strip()
        if core_api_url:
            resolved_bridge = HttpPlatformBridge(
                base_url=core_api_url,
                service_token=os.getenv("AGENT_SERVICE_TOKEN", ""),
            )

    orchestrator = AgentOrchestrator(
        llm=resolved_llm,
        characters=resolved_characters,
        skills=resolved_skills,
        tools=resolved_tools,
        guardrails=resolved_guardrails,
        platform_bridge=resolved_bridge,
    )

    return AgentServiceContainer(
        llm=resolved_llm,
        llm_manager=resolved_manager,
        guardrails=resolved_guardrails,
        characters=resolved_characters,
        skills=resolved_skills,
        tools=resolved_tools,
        orchestrator=orchestrator,
        outreach_service=outreach,
        discovery_service=discovery,
    )
