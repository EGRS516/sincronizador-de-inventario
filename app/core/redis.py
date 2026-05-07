"""Async Redis connection pool."""

from __future__ import annotations

import logging

import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger(__name__)

_pool: aioredis.ConnectionPool | None = None


async def init_redis() -> None:
    """Initialise the async Redis connection pool."""
    global _pool
    logger.info("Connecting to Redis at %s", settings.redis_url)
    _pool = aioredis.ConnectionPool.from_url(
        settings.redis_url,
        decode_responses=True,
        max_connections=20,
    )
    # Validate connectivity
    r = aioredis.Redis(connection_pool=_pool)
    await r.ping()
    logger.info("Redis connection pool ready")


async def close_redis() -> None:
    """Disconnect the Redis pool."""
    global _pool
    if _pool is not None:
        await _pool.disconnect()
        _pool = None
        logger.info("Redis connection pool closed")


def get_redis() -> aioredis.Redis:
    """Return a Redis client bound to the shared pool."""
    if _pool is None:
        raise RuntimeError("Redis pool not initialised — call init_redis() first")
    return aioredis.Redis(connection_pool=_pool)
