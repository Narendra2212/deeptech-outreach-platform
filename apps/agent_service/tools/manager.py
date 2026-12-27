"""Postiz-style Polymorphic ToolManager.

Discovers every ``@register_tool`` plugin dynamically — zero tool-specific
``if`` branches in the manager or orchestrator. Supports ``HIDDEN_AGENT_TOOLS``,
persona scoping, and permission filtering.
"""

from __future__ import annotations

import os
from typing import Any

# Ensure built-in tool plugins are registered on import
from apps.agent_service.tools import local_tools, platform_tools  # noqa: F401
from apps.agent_service.tools.base import (
    ToolAbstract,
    ToolExecutionContext,
    ToolResult,
    get_registered_tools,
)


class ToolManager:
    """Polymorphic registry and executor for agent tools."""

    def __init__(self, overrides: dict[str, ToolAbstract] | None = None) -> None:
        self._instances: dict[str, ToolAbstract] = {}
        for cls in get_registered_tools():
            self._instances[cls.name] = cls()
        if overrides:
            self._instances.update(overrides)

    def is_hidden(self, name: str) -> bool:
        raw = os.getenv("HIDDEN_AGENT_TOOLS", "")
        hidden = {t.strip().lower() for t in raw.split(",") if t.strip()}
        return name.lower() in hidden

    def get(self, name: str) -> ToolAbstract | None:
        if self.is_hidden(name):
            return None
        return self._instances.get(name)

    def tools_for_persona(
        self,
        *,
        allowed_tool_names: tuple[str, ...],
        caller_permissions: frozenset[str],
    ) -> list[ToolAbstract]:
        """Return only the tools both allowed for this persona and permitted for the caller."""
        allowed_set = set(allowed_tool_names)
        selected: list[ToolAbstract] = []
        for name, tool in self._instances.items():
            if name not in allowed_set or self.is_hidden(name):
                continue
            if tool.required_permissions and not any(
                p in caller_permissions for p in tool.required_permissions
            ):
                continue
            selected.append(tool)
        return selected

    def list_all(self) -> list[dict[str, Any]]:
        return [
            tool.describe_metadata()
            for name, tool in sorted(self._instances.items())
            if not self.is_hidden(name)
        ]

    async def execute(
        self,
        name: str,
        raw_args: dict[str, Any],
        ctx: ToolExecutionContext,
    ) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(tool_name=name, ok=False, error=f"Tool '{name}' is not available")
        return await tool.safe_execute(raw_args, ctx)
