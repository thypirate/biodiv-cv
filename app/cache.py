from __future__ import annotations

import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager
from functools import wraps
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.config import settings
from app.redis_db import get_cache, is_available, set_cache

_redis_stats = {"hits": 0, "fresh": 0, "writes": 0, "fallbacks": 0, "errors": 0}
# One lock per key with a call in flight, plus how many callers use it.
_locks: dict[str, asyncio.Lock] = {}
_lock_users: dict[str, int] = {}


def _key(prefix: str, args: tuple, kwargs: dict) -> str:
    blob = json.dumps([args, sorted(kwargs.items())], default=str, sort_keys=True)
    return f"{prefix}:{hashlib.sha1(blob.encode()).hexdigest()}"


@asynccontextmanager
async def _key_lock(key: str):
    """Let one caller per key go to the upstream; the others wait here.

    The last caller to leave removes the lock, so a long-lived process does
    not keep one lock for every key it has ever fetched.
    """
    lock = _locks.setdefault(key, asyncio.Lock())
    _lock_users[key] = _lock_users.get(key, 0) + 1
    try:
        async with lock:
            yield
    finally:
        _lock_users[key] -= 1
        if _lock_users[key] == 0:
            del _lock_users[key]
            _locks.pop(key, None)


def cache_stats() -> dict[str, Any]:
    """What the cache has done since boot, as /health reports it.

    `hits` are requests answered from Redis without touching the upstream,
    `fresh` the upstream calls that followed a miss or a stale entry, `writes`
    what was stored, and `fallbacks` the times an upstream failed and a stale
    value was served instead of an error. `errors` counts upstream failures
    with nothing stale to fall back on, which are the ones a client sees.
    """
    total = _redis_stats["hits"] + _redis_stats["fresh"]
    return {
        "enabled": is_available(),
        "hit_rate": round(_redis_stats["hits"] / total, 3) if total else None,
        **_redis_stats,
    }


def _retention(ttl: int | None) -> int | None:
    """How long a value is kept *after* it goes stale, so it can still answer
    when the upstream is down. Beyond this the entry is gone and an upstream
    failure becomes a 502."""
    if ttl is None:
        return None
    return ttl * settings.cache_fallback_factor


async def _read(key: str, ttl: int) -> tuple[bool, Any] | None:
    """`(is_fresh, value)` for a stored entry, or None if there is no usable one."""
    cached = await get_cache(key)
    if not cached:
        return None
    try:
        entry = json.loads(cached)
        value, stored_at = entry["v"], entry["t"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None  # written by an older version; refetch
    if stored_at is None:
        return None
    return time.time() - stored_at < ttl, value


async def _store(key: str, payload: str, ttl: int | None) -> None:
    if await set_cache(key, payload, _retention(ttl)):
        _redis_stats["writes"] += 1


def cached_redis(ttl: int = 300):
    """Read-through cache with a stale-if-error fallback.

    A value within its `ttl` is served straight from Redis, which is what keeps
    repeated requests off the upstream — fan-out endpoints like
    `/v1/species/top` make dozens of calls per request, so this is the
    difference between one client costing one upstream call and costing dozens.

    Past `ttl` the entry is stale but kept (see `_retention`): the upstream is
    asked for a fresh value, and only if that *fails* is the stale one served.
    So an upstream outage degrades to older data rather than an error, which it
    could not do if stale entries were simply dropped.

    Parallel requests that miss or find a stale value wait on one lock per key,
    so they make one upstream call, not one per request. The store is awaited
    before the lock is released, so the waiting requests read the new value.

    Redis being unavailable is not an error: `get_cache` returns None and every
    call falls through to the upstream, exactly as before Redis existed.
    """

    def decorator(func):
        prefix = f"{func.__module__}.{func.__qualname__}"

        @wraps(func)
        async def wrapper(*args, **kwargs):
            key = _key(prefix, args, kwargs)
            cached = await _read(key, ttl)
            if cached and cached[0]:
                _redis_stats["hits"] += 1
                return cached[1]

            async with _key_lock(key):
                # Another request may have refreshed the key while we waited.
                cached = await _read(key, ttl)
                if cached and cached[0]:
                    _redis_stats["hits"] += 1
                    return cached[1]
                stale = cached[1] if cached else None

                try:
                    result = await func(*args, **kwargs)
                except Exception:
                    if stale is not None:
                        _redis_stats["fallbacks"] += 1
                        return stale
                    _redis_stats["errors"] += 1
                    raise

                _redis_stats["fresh"] += 1
                payload = json.dumps({"t": time.time(), "v": jsonable_encoder(result)})
                await _store(key, payload, ttl)
                return result

        return wrapper

    return decorator
