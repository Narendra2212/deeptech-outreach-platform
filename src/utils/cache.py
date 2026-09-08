"""Caching utilities using Redis."""
import json
import pickle
from typing import Any, Optional
from datetime import timedelta

import redis

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class CacheManager:
    """Redis-based cache manager."""

    def __init__(self):
        self._redis: Optional[redis.Redis] = None
        self._connect()

    def _connect(self) -> None:
        """Connect to Redis."""
        try:
            redis_url = str(settings.redis_url)
            self._redis = redis.from_url(
                redis_url,
                password=settings.redis_password,
                decode_responses=False,
            )
            self._redis.ping()
            logger.info("Connected to Redis")
        except Exception as e:
            logger.warning("Redis connection failed, using in-memory fallback", error=str(e))
            self._redis = None
            self._memory_cache: dict[str, Any] = {}

    def get(self, key: str) -> Optional[Any]:
        """Get value from cache."""
        try:
            if self._redis:
                data = self._redis.get(key)
                if data:
                    return pickle.loads(data)
            else:
                return self._memory_cache.get(key)
        except Exception as e:
            logger.warning("Cache get error", key=key, error=str(e))
        return None

    def set(
        self,
        key: str,
        value: Any,
        ttl: Optional[int] = None,
    ) -> None:
        """Set value in cache."""
        try:
            if self._redis:
                data = pickle.dumps(value)
                if ttl:
                    self._redis.setex(key, ttl, data)
                else:
                    self._redis.set(key, data)
            else:
                self._memory_cache[key] = value
        except Exception as e:
            logger.warning("Cache set error", key=key, error=str(e))

    def delete(self, key: str) -> None:
        """Delete value from cache."""
        try:
            if self._redis:
                self._redis.delete(key)
            else:
                self._memory_cache.pop(key, None)
        except Exception as e:
            logger.warning("Cache delete error", key=key, error=str(e))

    def exists(self, key: str) -> bool:
        """Check if key exists in cache."""
        try:
            if self._redis:
                return bool(self._redis.exists(key))
            return key in self._memory_cache
        except Exception:
            return False

    def get_or_set(
        self,
        key: str,
        factory: callable,
        ttl: Optional[int] = None,
    ) -> Any:
        """Get from cache or set using factory."""
        value = self.get(key)
        if value is None:
            value = factory()
            self.set(key, value, ttl)
        return value
