"""Postiz-inspired ToolAbstract + @register_tool decorator.

Clean separation of concerns:
- Tools declare their own Pydantic input schema, side-effect classification,
  and required permissions.
- ToolManager discovers & exposes tools polymorphically — ZERO tool-specific
  ``if`` statements inside the orchestrator!
- ``safe_execute`` validates inputs, enforces output size bounds, times execution,
  and never throws unhandled exceptions back into the LLM reasoning loop.
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from packages.contracts.agents import FinancialFactsDTO
from packages.skills.loader import SkillManager

SideEffectKind = Literal["read", "draft_write", "external_action"]

MAX_TOOL_OUTPUT_CHARS = 8_000


class PlatformBridgePort(Protocol):
    """Port for Platform HTTP proxy tools (zero SQLAlchemy inside apps/agent_service)."""

    async def get_workspace_snapshot(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]: ...

    async def list_campaigns(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 15,
    ) -> dict[str, Any]: ...

    async def search_crm(
        self,
        *,
        query: str,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 10,
    ) -> dict[str, Any]: ...

    async def search_investors(
        self,
        *,
        query: str,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 10,
    ) -> dict[str, Any]: ...

    async def get_financial_facts(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
        basis: str = "actual",
        for_external_use: bool = False,
    ) -> dict[str, Any]: ...

    async def get_company_profile(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]: ...

    async def get_campaign_summary(
        self,
        *,
        campaign_id: int,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]: ...


@dataclass
class ToolExecutionContext:
    trace_id: str
    character: str
    caller_actor: str
    caller_permissions: frozenset[str]
    skill_manager: SkillManager
    platform_bridge: PlatformBridgePort | None = None
    financial_facts: FinancialFactsDTO | None = None
    extra_context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    tool_name: str
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    duration_ms: int = 0

    def to_json_text(self, max_chars: int = MAX_TOOL_OUTPUT_CHARS) -> str:
        payload = {"ok": self.ok, "data": self.data} if self.ok else {"ok": False, "error": self.error}
        raw = json.dumps(payload, default=str)
        if len(raw) <= max_chars:
            return raw
        return raw[:max_chars] + f"… [truncated {len(raw) - max_chars} chars]"

    def preview(self, limit: int = 240) -> str:
        text = self.to_json_text(max_chars=limit)
        return text


class ToolAbstract(ABC):
    """Base contract for every local or platform-proxy tool available to agents."""

    name: ClassVar[str]
    description: ClassVar[str]
    input_schema: ClassVar[type[BaseModel]]
    side_effect: ClassVar[SideEffectKind] = "read"
    required_permissions: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def to_declaration(cls) -> dict[str, Any]:
        """Return normalized JSON Schema tool declaration (usable by Gemini & OpenAI)."""
        schema = cls.input_schema.model_json_schema()
        schema.pop("title", None)
        return {
            "name": cls.name,
            "description": cls.description,
            "parameters": schema,
        }

    @classmethod
    def describe_metadata(cls) -> dict[str, Any]:
        return {
            "name": cls.name,
            "description": cls.description,
            "side_effect": cls.side_effect,
            "required_permissions": list(cls.required_permissions),
            "parameters": cls.to_declaration()["parameters"],
        }

    @abstractmethod
    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        """Execute validated arguments and return JSON-serializable dict."""

    async def safe_execute(
        self, raw_args: dict[str, Any], ctx: ToolExecutionContext
    ) -> ToolResult:
        started = time.perf_counter()
        if self.required_permissions and not any(
            p in ctx.caller_permissions for p in self.required_permissions
        ):
            elapsed = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                tool_name=self.name,
                ok=False,
                error=f"Missing required permission (any of: {', '.join(self.required_permissions)})",
                duration_ms=elapsed,
            )
        try:
            validated = self.input_schema.model_validate(raw_args or {})
        except ValidationError as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                tool_name=self.name,
                ok=False,
                error=f"Invalid tool arguments: {exc.errors()[0]['msg']}",
                duration_ms=elapsed,
            )
        try:
            data = await self.run(validated, ctx)
            elapsed = int((time.perf_counter() - started) * 1000)
            return ToolResult(tool_name=self.name, ok=True, data=data, duration_ms=elapsed)
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                tool_name=self.name,
                ok=False,
                error=str(exc),
                duration_ms=elapsed,
            )


_ToolCls = TypeVar("_ToolCls", bound=type[ToolAbstract])
_TOOL_REGISTRY: dict[str, type[ToolAbstract]] = {}


def register_tool(cls: _ToolCls) -> _ToolCls:
    """Declarative tool plugin registration (mirrors Postiz @register_provider)."""
    name = getattr(cls, "name", "").strip()
    if not name:
        raise ValueError(f"Tool {cls.__name__} must define a non-empty name")
    _TOOL_REGISTRY[name] = cls
    return cls


def get_registered_tools() -> list[type[ToolAbstract]]:
    return [cls for _, cls in sorted(_TOOL_REGISTRY.items())]
