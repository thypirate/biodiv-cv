from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
import uuid
from functools import wraps
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app import telemetry
from app.config import settings
from app.redis_db import acquire_lock, get_cache, is_available, release_lock, set_cache

_redis_stats = {
    "hits": 0,
    "fresh": 0,
    "coalesced": 0,
    "writes": 0,
    "fallbacks": 0,
    "errors": 0,
}
# One future per key being fetched, resolved with the result or the error.
_flights: dict[str, asyncio.Future] = {}
# A lock in Redis keeps replicas from fetching the same key at once. Its life
# covers the longest upstream call: every attempt can use the full
# http_timeout, and each retry waits 0.4 * 2**n seconds before it starts.
# A 25% margin covers connection and JSON overhead. Redis SET EX takes whole
# seconds, so the value is an int.
def _lock_ttl_seconds(timeout: float, retries: int) -> int:
    attempts = retries + 1
    backoff = 0.4 * (2 ** (attempts - 1) - 1)
    return max(1, math.ceil((attempts * timeout + backoff) * 1.25))


_LOCK_TTL_SECONDS = _lock_ttl_seconds(settings.http_timeout, settings.http_retries)
_LOCK_POLL_SECONDS = 0.2


# How each counter is named on a span. `writes` is not an outcome of a call.
_RESULTS = {
    "hits": "hit",
    "fresh": "fresh",
    "coalesced": "coalesced",
    "fallbacks": "fallback",
    "errors": "error",
}


def _count(outcome: str) -> None:
    _redis_stats[outcome] += 1
    telemetry.set_attribute("cvbio.cache.result", _RESULTS[outcome])


def _key(prefix: str, args: tuple, kwargs: dict) -> str:
    blob = json.dumps([args, sorted(kwargs.items())], default=str, sort_keys=True)
    return f"{prefix}:{hashlib.sha1(blob.encode()).hexdigest()}"


def cache_stats() -> dict[str, Any]:
    """What the cache has done since boot, as /health reports it.

    `hits` are decorated source calls answered from a fresh cached value, and
    `fresh` are calls that reach the upstream after a miss or a stale entry.
    `coalesced` counts calls that shared another call's upstream work, in this
    process or in another replica; they are not hits, so `hit_rate` only
    measures how often an existing cached value answered a call. `writes` is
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


async def _read(key: str, ttl: int) -> tuple[bool, Any]:
    """`(is_fresh, value)`; `(False, None)` when there is no usable entry."""
    cached = await get_cache(key)
    if not cached:
        return False, None
    try:
        entry = json.loads(cached)
        value, stored_at = entry["v"], entry["t"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return False, None  # written by an older version; refetch
    if stored_at is None:
        return False, None
    return time.time() - stored_at < ttl, value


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

    Parallel requests that miss or find a stale value share one upstream call
    for that key. The first request makes the call and stores the result; the
    others wait for it and get the same value, or the same error, so an outage
    does not make each of them try the upstream again. The store is awaited
    before the waiters are released, so they never see the old entry.

    Requests in other replicas wait on a Redis lock for the same key. They poll
    Redis for the value the lock holder stores. If the lock is not released by
    the time its life ends, the waiting request calls the upstream itself.

    Redis being unavailable is not an error: `get_cache` returns None and every
    call falls through to the upstream, exactly as before Redis existed.
    """

    def decorator(func):
        prefix = f"{func.__module__}.{func.__qualname__}"
        span_name = f"cache {func.__module__.rpartition('.')[2]}.{func.__name__}"

        async def cached_call(*args, **kwargs):
            key = _key(prefix, args, kwargs)
            while True:
                fresh, value = await _read(key, ttl)
                if fresh:
                    _count("hits")
                    return value

                flight = _flights.get(key)
                if flight is None:
                    break
                try:
                    result = await asyncio.shield(flight)
                except asyncio.CancelledError:
                    if flight.cancelled():
                        continue  # the caller of the upstream was cancelled; try again
                    raise
                _count("coalesced")
                return result

            stale = value
            flight = asyncio.get_running_loop().create_future()
            _flights[key] = flight
            lock_key = f"lock:{key}"
            token = uuid.uuid4().hex
            deadline = time.monotonic() + _LOCK_TTL_SECONDS
            try:
                while not await acquire_lock(lock_key, token, _LOCK_TTL_SECONDS):
                    if time.monotonic() >= deadline:
                        break  # the lock holder is stuck; fetch anyway
                    await asyncio.sleep(_LOCK_POLL_SECONDS)
                    fresh, cached = await _read(key, ttl)
                    if fresh:
                        _count("coalesced")
                        flight.set_result(cached)
                        return cached

                try:
                    result = await func(*args, **kwargs)
                except Exception as exc:
                    # Only a failing upstream justifies serving stale data. A bug
                    # in the decorated function must surface, not hide behind it.
                    upstream_failed = (
                        isinstance(exc, HTTPException) and exc.status_code in (502, 504)
                    )
                    if upstream_failed and stale is not None:
                        _count("fallbacks")
                        flight.set_result(stale)
                        return stale
                    _count("errors")
                    flight.set_exception(exc)
                    flight.exception()  # no waiter may read it; do not log a warning
                    raise

                _count("fresh")
                payload = json.dumps({"t": time.time(), "v": jsonable_encoder(result)})
                if await set_cache(key, payload, _retention(ttl)):
                    _redis_stats["writes"] += 1
                flight.set_result(result)
                return result
            finally:
                if not flight.done():
                    flight.cancel()  # e.g. cancelled while storing; waiters retry
                try:
                    await release_lock(lock_key, token)
                finally:
                    _flights.pop(key, None)

        @wraps(func)
        async def wrapper(*args, **kwargs):
            with telemetry.span(span_name):
                return await cached_call(*args, **kwargs)

        return wrapper

    return decorator
