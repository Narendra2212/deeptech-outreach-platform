"""Ports for apps/agent-service (Dependency Inversion Principle)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class LLMResult:
    text: str
    tokens_used: int
    model: str


class LLMProviderPort(Protocol):
    """Abstract interface for any LLM backend (OpenAI, Gemini, Anthropic, local)."""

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
