from __future__ import annotations

import asyncio
import hashlib
import json
import time
from functools import wraps
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.config import settings
from app.redis_db import get_cache, is_available, set_cache

_redis_stats = {"hits": 0, "fresh": 0, "writes": 0, "fallbacks": 0, "errors": 0}
# Strong refs so background Redis updates aren't garbage-collected mid-flight.
_pending: set[asyncio.Task] = set()


def _key(prefix: str, args: tuple, kwargs: dict) -> str:
    blob = json.dumps([args, sorted(kwargs.items())], default=str, sort_keys=True)
    return f"{prefix}:{hashlib.sha1(blob.encode()).hexdigest()}"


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

    Redis being unavailable is not an error: `get_cache` returns None and every
    call falls through to the upstream, exactly as before Redis existed.
    """

    def decorator(func):
        prefix = f"{func.__module__}.{func.__qualname__}"

        @wraps(func)
        async def wrapper(*args, **kwargs):
            key = _key(prefix, args, kwargs)
            stale = None

            cached = await get_cache(key)
            if cached:
                try:
                    entry = json.loads(cached)
                    value, stored_at = entry["v"], entry["t"]
                except (json.JSONDecodeError, KeyError, TypeError):
                    value = stored_at = None  # written by an older version; refetch
                if stored_at is not None:
                    if time.time() - stored_at < ttl:
                        _redis_stats["hits"] += 1
                        return value
                    stale = value  # usable only if the upstream now fails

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
            task = asyncio.create_task(_store(key, payload, ttl))
            _pending.add(task)
            task.add_done_callback(_pending.discard)
            return result

        return wrapper

    return decorator
