"""The provider that finds companies and writes campaign emails."""

import json

import httpx
import pytest
from openai import AsyncOpenAI

from src.ai_engine.agents import providers
from src.ai_engine.agents.providers import ModelCallError, RefusingModel, SearchingModel


def answer(text="Hello"):
    return httpx.Response(
        200,
        json={
            "id": "r1", "object": "response", "created_at": 1, "model": "m", "status": "completed",
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
            "output": [{"type": "message", "id": "m1", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": text, "annotations": []}]}],
            "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10,
                      "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                      "output_tokens_details": {"reasoning_tokens": 0}},
        },
    )  # fmt: skip


def model(*answers):
    """The provider, and the requests it made to a stand-in server."""
    asked, waiting = [], list(answers)

    def reply(request):
        asked.append(json.loads(request.content))
        return waiting.pop(0)

    made = SearchingModel(
        "xAI", api_key="secret-key", base_url="https://api.x.ai/v1", model="grok", effort="low",
        fallback="older",
    )  # fmt: skip
    made._client = AsyncOpenAI(
        api_key="secret-key",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply)),
    )
    return made, asked


async def test_only_a_search_may_use_the_web():
    m, asked = model(answer(), answer())
    assert await m.complete("Hi", system="Rules") == "Hello"
    assert await m.search("Find") == "Hello"
    first, second = asked
    assert "tools" not in first and first["store"] is False and first["instructions"] == "Rules"
    assert second["tools"] == [{"type": "web_search"}]
    assert m.last_usage == {"in": 7, "out": 3}


async def test_a_retired_model_falls_back():
    m, asked = model(httpx.Response(404, json={"error": "no"}), answer())
    assert await m.complete("Hi") == "Hello"
    assert asked[1]["model"] == "older" and "reasoning" not in asked[1]


async def test_a_refused_key_is_not_repeated():
    m, _ = model(httpx.Response(401, json={"error": "bad key secret-key"}))
    with pytest.raises(ModelCallError) as told:
        await m.complete("Hi")
    assert "refused the API key" in str(told.value) and "secret-key" not in str(told.value)


async def test_one_key_serves_the_studio_and_campaigns(monkeypatch):
    monkeypatch.setattr(providers, "studio_key", lambda: "studio")
    found = await providers.get_outreach_model()
    assert found.provider == "xAI"
    monkeypatch.setattr(providers, "studio_key", lambda: "")
    settings = providers.get_settings()
    monkeypatch.setattr(settings, "openai_api_key", "other")
    assert (await providers.get_outreach_model()).provider == "OpenAI"
    monkeypatch.setattr(settings, "openai_api_key", None)
    assert isinstance(await providers.get_outreach_model(), RefusingModel)
