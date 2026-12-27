"""Zero-network deterministic fallback provider plugin for local dev & tests."""

from __future__ import annotations

from apps.agent_service.ports.llm import LLMResult
from apps.agent_service.providers.base import LLMProviderAbstract, register_llm_provider


@register_llm_provider
class DeterministicProvider(LLMProviderAbstract):
    """Grounded local template provider — always configured as lowest-priority safety net."""

    identifier = "deterministic"
    display_name = "Local Deterministic Template"
    default_model = "deterministic-local"
    free_tier_supported = True
    priority = 999
    required_env_vars = ()

    def __init__(self, model: str = "deterministic-local") -> None:
        super().__init__(model=model, max_retries=0)

    @classmethod
    def is_configured(cls) -> bool:
        return True

    @classmethod
    def from_env(cls) -> DeterministicProvider:
        return cls()

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        del system_prompt, max_tokens, temperature
        fields: dict[str, str] = {}
        first_line = ""
        for ln in user_prompt.splitlines():
            clean = ln.strip()
            if not clean:
                continue
            if not first_line:
                first_line = clean
            if ":" in clean and not clean.startswith("-"):
                k, _, v = clean.partition(":")
                fields[k.strip().lower()] = v.strip()

        note = fields.get("personal note / sheet context") or fields.get("personal note") or ""
        topic = fields.get("topic") or "our deep-tech prototype"
        ask = fields.get("ask") or "a short introductory call"
        sender = fields.get("sender") or "Aerora Dynamics"

        recipient = "there"
        if " email to " in first_line:
            recipient = first_line.split(" email to ", 1)[1].split("(", 1)[0].strip() or "there"

        parts = [f"Hi {recipient},"]
        if note and note.lower() != "none":
            parts.append(f"Noted from your profile: {note}.")
        parts.append(
            f"We are developing prototype technology focused on {topic}, and would value your perspective."
        )
        parts.append(f"Would you be open to {ask}?")
        parts.append(f"Best,\n{sender}")
        return LLMResult(text="\n\n".join(parts), tokens_used=0, model=self._model)
