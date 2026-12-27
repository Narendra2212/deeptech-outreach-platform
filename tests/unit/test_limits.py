"""How often, and with how much, an address may call."""

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request

from src.config.settings import Settings
from src.core import limits
from src.core.limits import Counter, Limits


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(limits, "ALL", (60, 8))
    monkeypatch.setattr(limits, "PUBLIC", (60, 3))
    monkeypatch.setattr(limits, "REFUSED", (600, 2))
    app = FastAPI()

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def anything(path: str, request: Request):
        if path == "api/closed":
            raise HTTPException(401)
        return {"size": len(await request.body())}

    app.add_middleware(Limits, settings=Settings(APP_ENV="production", API_KEY="k"))

    async def call(path, address="8.8.8.8", *, body=None, **headers):
        transport = httpx.ASGITransport(app=app, client=("172.18.0.2", 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {k.replace("_", "-"): v for k, v in headers.items()}
            headers["X-Forwarded-For"] = address
            return await client.request(
                "POST" if body is not None else "GET", path, content=body, headers=headers
            )

    return call


async def test_one_address_is_held_back_and_others_are_not(ask):
    assert [(await ask("/api/x")).status_code for _ in range(9)] == [200] * 8 + [429]
    held = await ask("/api/x")
    assert 1 <= int(held.headers["Retry-After"]) <= 61
    # The interface itself still loads, to be able to say so.
    assert (await ask("/ui/")).status_code == 200
    assert (await ask("/api/x", "9.9.9.9")).status_code == 200


async def test_open_pages_have_a_lower_limit(ask):
    path = "/api/auth/options"
    assert [(await ask(path)).status_code for _ in range(4)] == [200] * 3 + [429]
    assert (await ask("/api/x")).status_code == 200


async def test_trying_keys_ends_soon(ask):
    codes = [(await ask("/api/closed", X_API_Key=str(n))).status_code for n in range(3)]
    assert codes == [401, 401, 429]


async def test_a_forged_address_does_not_help(ask):
    # Our proxy writes the last entry. The rest is the caller's own word.
    codes = [(await ask("/api/x", f"1.1.1.{n}, 8.8.8.8")).status_code for n in range(9)]
    assert codes[-1] == 429


async def test_one_network_of_version_six_counts_as_one(ask):
    for n in range(8):
        await ask("/api/x", f"2606:4700::{n + 1}")
    assert (await ask("/api/x", "2606:4700::ffff")).status_code == 429


async def test_people_behind_one_private_address_are_not_counted_together(ask):
    assert {(await ask("/api/x", "192.168.1.4")).status_code for _ in range(12)} == {200}


async def test_only_somebody_signed_in_may_send_much(ask):
    big = b"x" * (limits.STRANGERS_BYTES + 1)
    assert (await ask("/api/x", body=big)).status_code == 413
    assert (await ask("/api/auth/login", body=big, Authorization="Bearer x")).status_code == 413
    assert (await ask("/api/x", body=b"small")).json() == {"size": 5}
    assert (await ask("/api/x", body=big, Authorization="Bearer x")).status_code == 200

    async def pieces():
        for _ in range(limits.STRANGERS_BYTES // 1000 + 2):
            yield b"x" * 1000

    # Without saying its length beforehand.
    assert (await ask("/api/x", body=pieces())).status_code == 413


def test_counting_does_not_fill_the_memory(monkeypatch):
    monkeypatch.setattr(limits, "MOST_ADDRESSES", 3)
    counter = Counter(60, 1)
    for n in range(10):
        counter.count(str(n), 0)
    assert len(counter.seen) <= 3
    counter = Counter(60, 1)
    counter.count("a", 0)
    assert counter.wait("a", 30) and not counter.wait("a", 60)
    assert counter.count("a", 61) == 1
