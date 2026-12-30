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
    "SearchingModel",
    "get_default_model",
    "get_outreach_model",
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


class AgentServiceModel:
    """Bridges legacy SkillAgent / src/agents callers onto the decoupled agent-service over HTTP.

    Never imports ``apps.agent_service`` in production paths; talks strictly over
    ``HttpAgentServiceClient`` using ``LLMCompleteRequest`` / ``LLMCompleteResponse``.
    """

    def __init__(self) -> None:
        import os

        from packages.contracts.providers import describe_active_llm_from_env
        from src.platform.clients.agent_client import HttpAgentServiceClient

        agent_url = os.getenv("AGENT_SERVICE_URL", "").strip()
        active = describe_active_llm_from_env()
        if not agent_url or not active["has_external_llm"]:
            raise ModelNotConfiguredError(
                "Agent service or external LLM API key is not configured. "
                "Set AGENT_SERVICE_URL and GEMINI_API_KEY / GROQ_API_KEY / XAI_API_KEY / OPENAI_API_KEY."
            )
        self._client = HttpAgentServiceClient(
            base_url=agent_url,
            service_token=os.getenv("AGENT_SERVICE_TOKEN", ""),
        )
        self.model = str(active["model"])
        self.provider = str(active["provider"])
        self.last_usage: dict[str, int] | None = None

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        import uuid

        from packages.contracts.agents import LLMCompleteRequest
        from src.platform.errors import ExternalServiceError

        try:
            res = await self._client.complete_llm(
                LLMCompleteRequest(
                    trace_id=uuid.uuid4().hex,
                    system_prompt=system or "",
                    user_prompt=prompt,
                    max_tokens=2000,
                    temperature=0.0,
                )
            )
        except ExternalServiceError as exc:
            raise ModelCallError(f"{self.provider} request via agent-service failed: {exc}") from exc

        self.model = res.model
        self.provider = res.provider
        self.last_usage = {"total": res.tokens_used}
        if not res.text.strip():
            raise ModelCallError(f"{res.provider} returned an empty completion")
        return res.text.strip()


def get_default_model() -> AgentServiceModel | OpenAIModel | RefusingModel:
    """Return the active provider via LLMProviderManager (Gemini/OpenAI/etc.), or refuse.

    Never raises: callers get a provider object either way, and an unconfigured
    deployment fails at generation time with a clear reason rather than at
    import time.
    """
    try:
        return AgentServiceModel()
    except ModelNotConfiguredError:
        pass

    try:
        return OpenAIModel()
    except ModelNotConfiguredError as exc:
        logger.warning("No language model configured", reason=str(exc))
        return RefusingModel(str(exc))


class SearchingModel:
    """A provider reached through the Responses API, which can also search the web.

    xAI and OpenAI both offer it. The search runs at the provider: the model
    never reaches our network, our records or any other tool.
    """

    XAI_MODEL = "grok-4.7"
    #: Used when xAI refuses the model or its effort setting, as the content studio does.
    XAI_FALLBACK = "grok-4.20-0309-non-reasoning"

    def __init__(
        self,
        provider: str,
        *,
        api_key: str,
        base_url: str | None = None,
        model: str,
        search_model: str | None = None,
        fallback: str | None = None,
        effort: str | None = None,
        timeout: float = 300.0,
    ):
        from openai import AsyncOpenAI

        self.provider = provider
        self.model = model
        self.search_model = search_model or model
        self.fallback = fallback
        self.effort = effort
        self.last_usage: dict[str, int] | None = None
        self._client = AsyncOpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout, max_retries=1
        )

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        return await self._ask(self.model, prompt, system, max_output_tokens=4000)

    async def search(self, prompt: str, *, system: str | None = None) -> str:
        """Answer after searching the web. What comes back still needs checking."""
        return await self._ask(
            self.search_model,
            prompt,
            system,
            max_output_tokens=8000,
            tools=[{"type": "web_search"}],
        )

    async def _ask(self, model: str, prompt: str, system: str | None, **options) -> str:
        from openai import APIError, APIStatusError

        request = {"input": prompt, "instructions": system, "store": False, **options}
        effort = {"reasoning": {"effort": self.effort}} if self.effort else {}
        try:
            try:
                response = await self._client.responses.create(model=model, **request, **effort)
            except APIStatusError as exc:
                if not self.fallback or exc.status_code not in (400, 404, 422):
                    raise
                logger.warning("Model refused the request", model=model, status=exc.status_code)
                model = self.fallback
                response = await self._client.responses.create(model=model, **request)
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            logger.error("Model call failed", provider=self.provider, model=model, status=status)
            raise ModelCallError(_in_words(self.provider, status)) from exc
        usage = getattr(response, "usage", None)
        self.last_usage = {"in": usage.input_tokens, "out": usage.output_tokens} if usage else None
        text = (response.output_text or "").strip()
        if not text:
            raise ModelCallError(f"{self.provider} returned an empty answer")
        return text


def _in_words(provider: str, status: int | None) -> str:
    """Why a call failed, without repeating the provider's text, which can quote the key."""
    if status in (401, 403):
        return f"{provider} refused the API key. Check it, and that the account has credit."
    if status == 402:
        return f"The {provider} account has no credit left"
    if status == 429:
        return f"{provider} says there were too many requests, or the credit has run out"
    return f"{provider} did not answer" + (f" (error {status})" if status else "")


def studio_key() -> str:
    """Return the configured xAI API key from Core env/secrets (never queries content_studio DB)."""
    import os

    return os.getenv("XAI_API_KEY", "").strip()


async def get_outreach_model() -> SearchingModel | RefusingModel:
    """The model that finds companies and writes campaign emails."""
    import asyncio
    import os

    if key := await asyncio.to_thread(studio_key):
        return SearchingModel(
            "xAI",
            api_key=key,
            base_url=os.getenv("XAI_BASE_URL", "https://api.x.ai/v1"),
            model=os.getenv("XAI_MODEL_TEXT", "").strip() or SearchingModel.XAI_MODEL,
            fallback=SearchingModel.XAI_FALLBACK,
            effort="low",
        )
    settings = get_settings()
    if settings.openai_api_key:
        return SearchingModel(
            "OpenAI",
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            search_model=settings.openai_search_model,
        )
    return RefusingModel(
        "No AI key is set. Add the xAI key in the content studio's Setup, or an OpenAI key in "
        "Settings."
    )
