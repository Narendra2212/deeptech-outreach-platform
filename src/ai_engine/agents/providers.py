"""Language model providers implementing the :class:`LanguageModel` protocol.

Two implementations ship:

* :class:`OpenAIModel` — calls the OpenAI chat completions API.
* :class:`RefusingModel` — the default when no provider is configured. It
  raises instead of returning text, so a missing API key surfaces as an
  explicit error rather than an agent silently producing nothing.

There is deliberately no mock or canned-response provider here. Tests supply
their own stub; shipping a fake that returns plausible text would make it
possible to run a financial workflow against fabricated prose without noticing.
"""

from __future__ import annotations

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "ModelNotConfiguredError",
    "ModelCallError",
    "OpenAIModel",
    "RefusingModel",
    "get_default_model",
]


class ModelNotConfiguredError(RuntimeError):
    """Raised when a language model is needed but none is configured."""


class ModelCallError(RuntimeError):
    """Raised when a provider call fails.

    Wraps the provider's own exception so callers do not need to import the
    provider SDK to handle failure.
    """


class RefusingModel:
    """Stands in for an unconfigured provider by refusing every call.

    Used as the default so that an agent constructed without a provider fails
    loudly at the point of generation rather than appearing to work.
    """

    def __init__(self, reason: str = "No language model provider is configured."):
        self.reason = reason

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        raise ModelNotConfiguredError(self.reason)


class OpenAIModel:
    """OpenAI chat completions provider.

    Args:
        api_key: API key. Falls back to ``OPENAI_API_KEY`` from settings.
        model: Model name. Falls back to ``OPENAI_MODEL`` from settings.
        temperature: Sampling temperature. Defaults to 0 because these agents
            summarise supplied facts; sampling variety is not wanted where the
            output describes company finances.
        timeout: Per-request timeout in seconds.
        max_output_tokens: Upper bound on response length.

    Raises:
        ModelNotConfiguredError: If no API key is available.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        timeout: float = 60.0,
        max_output_tokens: int = 2000,
    ):
        settings = get_settings()
        key = api_key or settings.openai_api_key
        if not key:
            raise ModelNotConfiguredError(
                "OPENAI_API_KEY is not set. Configure it, or pass a different "
                "LanguageModel implementation to the agent."
            )

        # Imported here rather than at module scope so this module stays
        # importable where the SDK is absent.
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=key, timeout=timeout)
        self.model = model or settings.openai_model
        self.temperature = temperature
        self.last_usage: dict[str, int] | None = None
        self.max_output_tokens = max_output_tokens

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        """Return a completion for ``prompt``.

        Raises:
            ModelCallError: If the provider call fails or returns no content.
        """
        from openai import APIError

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=self.temperature,
                max_tokens=self.max_output_tokens,
            )
        except APIError as exc:
            logger.error("OpenAI call failed", model=self.model, error=str(exc))
            raise ModelCallError(f"OpenAI request failed: {exc}") from exc

        usage = getattr(response, "usage", None)
        self.last_usage = (
            {"in": usage.prompt_tokens, "out": usage.completion_tokens} if usage else None
        )
        if not response.choices:
            raise ModelCallError("OpenAI returned no choices")

        content = response.choices[0].message.content
        if not content or not content.strip():
            # An empty completion must not be persisted as an agent's answer.
            raise ModelCallError("OpenAI returned an empty completion")

        logger.info(
            "OpenAI completion received",
            model=self.model,
            prompt_chars=len(prompt),
            output_chars=len(content),
        )
        return content.strip()


def get_default_model() -> OpenAIModel | RefusingModel:
    """Return the configured provider, or one that refuses.

    Never raises: callers get a provider object either way, and an unconfigured
    deployment fails at generation time with a clear reason rather than at
    import time.
    """
    try:
        return OpenAIModel()
    except ModelNotConfiguredError as exc:
        logger.warning("No language model configured", reason=str(exc))
        return RefusingModel(str(exc))
