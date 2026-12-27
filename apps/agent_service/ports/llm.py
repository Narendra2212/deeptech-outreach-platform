"""Ports for apps/agent_service (Dependency Inversion Principle)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class LLMResult:
    text: str
    tokens_used: int
    model: str


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    """Normalized tool call emitted by any LLM provider (Gemini, OpenAI, etc.)."""

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LLMToolTurn:
    """Single reasoning turn from an LLM that may request tool calls or finish with text."""

    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tokens_used: int = 0
    model: str = "unknown"
    raw_provider_steps: list[dict[str, Any]] = field(default_factory=list)


class LLMProviderPort(Protocol):
    """Abstract interface for any LLM backend (Gemini, OpenAI, Anthropic, local)."""

    @property
    def model_name(self) -> str: ...

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult: ...

    async def complete_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 1200,
    ) -> LLMToolTurn: ...
