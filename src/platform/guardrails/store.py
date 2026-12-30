"""Pluggable state store for AgentGuardrailPipeline (multi-replica safe).

Follows HIMS backend architecture rules:
- Redis is used only through a typed port (`GuardrailStorePort`).
- Locks use `SET NX PX` + unique owner token + atomic Lua release.
- Daily token budgets use atomic `INCRBY` + TTL expiry.
- If Redis is unreachable, falls back cleanly to local memory rather than
  turning Redis into a hard single point of failure.
"""

from __future__ import annotations

import logging
import uuid
from typing import Protocol

logger = logging.getLogger(__name__)

_LUA_RELEASE_LOCK = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


class GuardrailStorePort(Protocol):
    def get_tokens_used(self, day_key: str) -> int: ...
    def add_tokens(self, day_key: str, amount: int) -> int: ...
    def acquire_lock(self, lock_key: str, *, ttl_ms: int = 120_000) -> bool: ...
    def release_lock(self, lock_key: str) -> None: ...


class InMemoryGuardrailStore:
    """Fast in-memory store for unit tests and single-process dev."""

    def __init__(self) -> None:
        self._tokens: dict[str, int] = {}
        self._locks: set[str] = set()

    def get_tokens_used(self, day_key: str) -> int:
        return self._tokens.get(day_key, 0)

    def add_tokens(self, day_key: str, amount: int) -> int:
        new_val = self._tokens.get(day_key, 0) + max(0, amount)
        self._tokens[day_key] = new_val
        return new_val

    def acquire_lock(self, lock_key: str, *, ttl_ms: int = 120_000) -> bool:
        del ttl_ms
        if lock_key in self._locks:
            return False
        self._locks.add(lock_key)
        return True

    def release_lock(self, lock_key: str) -> None:
        self._locks.discard(lock_key)


class RedisGuardrailStore:
    """Multi-replica Redis store using atomic counters and SET NX PX + Lua locks."""

    def __init__(self, redis_url: str, *, namespace: str = "deeptech:guardrails") -> None:
        self._redis_url = redis_url
        self._ns = namespace
        self._fallback = InMemoryGuardrailStore()
        self._lock_tokens: dict[str, str] = {}
        self._client = self._connect()

    def _connect(self):
        try:
            import redis

            return redis.Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis guardrail store unavailable; using memory fallback: %s", exc)
            return None

    def _token_key(self, day_key: str) -> str:
        return f"{self._ns}:tokens:{day_key}"

    def _lock_key(self, lock_key: str) -> str:
        return f"{self._ns}:lock:{lock_key}"

    def get_tokens_used(self, day_key: str) -> int:
        if self._client is None:
            return self._fallback.get_tokens_used(day_key)
        try:
            val = self._client.get(self._token_key(day_key))
            return int(val) if val is not None else 0
        except Exception:  # noqa: BLE001
            return self._fallback.get_tokens_used(day_key)

    def add_tokens(self, day_key: str, amount: int) -> int:
        inc = max(0, amount)
        if self._client is None:
            return self._fallback.add_tokens(day_key, inc)
        try:
            key = self._token_key(day_key)
            pipe = self._client.pipeline()
            pipe.incrby(key, inc)
            pipe.expire(key, 172_800)  # 48h TTL
            res = pipe.execute()
            return int(res[0])
        except Exception:  # noqa: BLE001
            return self._fallback.add_tokens(day_key, inc)

    def acquire_lock(self, lock_key: str, *, ttl_ms: int = 120_000) -> bool:
        if self._client is None:
            return self._fallback.acquire_lock(lock_key, ttl_ms=ttl_ms)
        token = uuid.uuid4().hex
        try:
            acquired = bool(self._client.set(self._lock_key(lock_key), token, nx=True, px=ttl_ms))
            if acquired:
                self._lock_tokens[lock_key] = token
            return acquired
        except Exception:  # noqa: BLE001
            return self._fallback.acquire_lock(lock_key, ttl_ms=ttl_ms)

    def release_lock(self, lock_key: str) -> None:
        if self._client is None:
            self._fallback.release_lock(lock_key)
            return
        token = self._lock_tokens.pop(lock_key, None)
        if not token:
            return
        try:
            self._client.eval(_LUA_RELEASE_LOCK, 1, self._lock_key(lock_key), token)
        except Exception:  # noqa: BLE001
            self._fallback.release_lock(lock_key)
