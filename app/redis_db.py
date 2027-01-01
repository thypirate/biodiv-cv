from __future__ import annotations

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import settings

log = logging.getLogger(__name__)

redis: Redis | None = None


async def init_redis() -> None:
    """Connect at startup; Redis is required outside test mode."""
    global redis

    if settings.testing:
        log.info("Redis disabled in test mode")
        redis = None
        return

    client = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        db=settings.redis_db,
        username=settings.redis_username,
        password=settings.redis_pwd,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
    )

    try:
        await client.ping()
    except (RedisError, OSError) as exc:
        await _quietly_close(client)
        redis = None
        raise RuntimeError(
            f"Required Redis is unavailable at {settings.redis_host}:{settings.redis_port}"
        ) from exc

    redis = client
    log.info("Redis connected at %s:%s db=%s",
             settings.redis_host, settings.redis_port, settings.redis_db)


async def close_redis() -> None:
    """Close the connection pool at app shutdown."""
    global redis
    if redis is not None:
        await _quietly_close(redis)
        redis = None


async def _quietly_close(client: Redis) -> None:
    try:
        await client.aclose()
    except (RedisError, OSError) as exc:
        log.warning("Error closing Redis: %s", type(exc).__name__)


def is_available() -> bool:
    return redis is not None


async def get_cache(key: str) -> str | None:
    if redis is None:
        return None
    try:
        value = await redis.get(key)
        return value.decode() if isinstance(value, bytes) else value
    except RedisError as exc:
        log.warning("Redis GET %s failed: %s", key, type(exc).__name__)
        return None


async def set_cache(key: str, value: str, ttl: int | None = 300) -> bool:
    if redis is None:
        return False
    try:
        await redis.set(key, value, ex=ttl)   # ex=None => no expiry
        return True
    except RedisError as exc:
        log.warning("Redis SET %s failed: %s", key, type(exc).__name__)
        return False


async def acquire_lock(key: str, token: str, ttl: int) -> bool:
    """Take a short-lived lock across replicas.

    True when the lock was taken, and also when Redis cannot answer: without
    Redis the call still runs, it just has no lock across replicas.
    """
    if redis is None:
        return True
    try:
        return bool(await redis.set(key, token, nx=True, ex=ttl))
    except RedisError as exc:
        log.warning("Redis lock %s failed: %s", key, type(exc).__name__)
        return True


_RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


async def release_lock(key: str, token: str) -> None:
    """Remove a lock only if this token still owns it."""
    if redis is None:
        return
    try:
        await redis.eval(_RELEASE_LOCK, 1, key, token)
    except RedisError as exc:
        log.warning("Redis unlock %s failed: %s", key, type(exc).__name__)

