"""Tests for app/cache.py.

There is one cache layer: `@cached_redis`, used by every `sources/` function.
It is read-through with a stale-if-error fallback — a fresh value is served
without touching the upstream, a stale one only when the upstream fails. These
pin both halves, because each without the other is a different cache: without
read-through it spares the upstream nothing, and without the fallback an
outage becomes a 502.
"""

import asyncio
import json
import time

import pytest
from fastapi import HTTPException

import app.cache as cache_module
from app.cache import cached_redis


class FakeRedis:
    """Stand-in for app.redis_db, which the cache module imported by name."""

    def __init__(self, store=None):
        self.store = dict(store or {})
        self.locks = {}
        self.lock_ttls = []
        self.sets = 0

    async def get_cache(self, key):
        return self.store.get(key)

    async def set_cache(self, key, value, ttl=None):
        self.store[key] = value
        self.sets += 1
        return True

    async def acquire_lock(self, key, token, ttl):
        self.lock_ttls.append(ttl)
        if key in self.locks:
            return False
        self.locks[key] = token
        return True

    async def release_lock(self, key, token):
        if self.locks.get(key) == token:
            del self.locks[key]


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache_module, "get_cache", fake.get_cache)
    monkeypatch.setattr(cache_module, "set_cache", fake.set_cache)
    monkeypatch.setattr(cache_module, "acquire_lock", fake.acquire_lock)
    monkeypatch.setattr(cache_module, "release_lock", fake.release_lock)
    return fake


def run(coroutine_factory):
    return asyncio.run(coroutine_factory())


def age_stored_entry(fake_redis):
    """Move the stored entry past its freshness window."""
    key, stored = next(iter(fake_redis.store.items()))
    entry = json.loads(stored)
    entry["t"] = time.time() - 3600
    fake_redis.store[key] = json.dumps(entry)


async def burst(fetch, count=5):
    return await asyncio.gather(*(fetch() for _ in range(count)))


def test_fresh_data_is_returned_and_stored(fake_redis):
    calls = []

    @cached_redis(ttl=60)
    async def fetch(name):
        calls.append(name)
        return {"name": name}

    assert run(lambda: fetch("gbif")) == {"name": "gbif"}
    assert calls == ["gbif"]
    assert fake_redis.sets == 1


def test_a_warm_cache_answers_without_calling_the_upstream(fake_redis):
    """The point of the cache: /v1/species/top fans out to dozens of calls per
    request, so a repeat must cost nothing upstream."""
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"ok": True}

    run(lambda: fetch())
    second = run(lambda: fetch())

    assert second == {"ok": True}
    assert len(calls) == 1, "the second request went to the upstream"


def test_a_stale_entry_is_revalidated(fake_redis):
    """Past its ttl a value is not served as-is: the upstream is asked again."""
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"generation": len(calls)}

    run(lambda: fetch())
    age_stored_entry(fake_redis)

    assert run(lambda: fetch()) == {"generation": 2}
    assert len(calls) == 2


def test_a_stale_value_is_served_when_the_upstream_fails(fake_redis):
    attempts = []

    @cached_redis(ttl=60)
    async def flaky():
        attempts.append(1)
        if len(attempts) > 1:
            raise HTTPException(status_code=504, detail="upstream is down")
        return {"name": "gbif"}

    run(lambda: flaky())
    age_stored_entry(fake_redis)

    assert run(lambda: flaky()) == {"name": "gbif"}
    assert len(attempts) == 2, "it should try the upstream before falling back"


def test_an_unexpected_error_is_not_hidden_by_a_stale_value(fake_redis):
    """A bug in the cached function must surface, not be masked by old data."""
    attempts = []

    @cached_redis(ttl=60)
    async def buggy():
        attempts.append(1)
        if len(attempts) > 1:
            raise TypeError("a bug, not an outage")
        return {"name": "gbif"}

    run(lambda: buggy())
    age_stored_entry(fake_redis)

    with pytest.raises(TypeError):
        run(lambda: buggy())
    assert len(attempts) == 2
    assert cache_module._flights == {}


def test_a_non_upstream_http_error_is_not_hidden_by_a_stale_value(fake_redis):
    attempts = []

    @cached_redis(ttl=60)
    async def not_found():
        attempts.append(1)
        if len(attempts) > 1:
            raise HTTPException(status_code=404, detail="not found")
        return {"name": "gbif"}

    run(lambda: not_found())
    age_stored_entry(fake_redis)

    with pytest.raises(HTTPException) as raised:
        run(lambda: not_found())
    assert raised.value.status_code == 404


def test_it_raises_when_the_upstream_fails_with_a_cold_cache(fake_redis):
    @cached_redis(ttl=60)
    async def broken():
        raise RuntimeError("upstream is down")

    with pytest.raises(RuntimeError):
        run(lambda: broken())


def test_an_unreachable_redis_degrades_instead_of_failing(monkeypatch):
    """redis_db returns None/False rather than raising when Redis is absent, so
    every call simply falls through to the upstream."""

    async def no_get(key):
        return None

    async def no_set(key, value, ttl=None):
        return False

    monkeypatch.setattr(cache_module, "get_cache", no_get)
    monkeypatch.setattr(cache_module, "set_cache", no_set)

    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"ok": True}

    assert run(lambda: fetch()) == {"ok": True}
    assert run(lambda: fetch()) == {"ok": True}
    assert len(calls) == 2


def test_parallel_requests_for_an_expired_key_make_one_upstream_call(fake_redis):
    """A stampede must not reach the upstream more than once per key."""
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        await asyncio.sleep(0.01)
        return {"generation": len(calls)}

    run(lambda: fetch())
    age_stored_entry(fake_redis)

    results = asyncio.run(burst(fetch))

    assert results == [{"generation": 2}] * 5
    assert len(calls) == 2, "each waiting request called the upstream"
    assert cache_module._flights == {}, "finished keys keep a flight forever"


def test_parallel_misses_share_one_upstream_call(fake_redis):
    """Concurrent cold requests also share a single upstream call."""
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        await asyncio.sleep(0.01)
        return {"ok": True}

    results = asyncio.run(burst(fetch))

    assert results == [{"ok": True}] * 5
    assert len(calls) == 1
    assert fake_redis.sets == 1
    assert fake_redis.locks == {}, "the lock was not released"
    assert all(isinstance(ttl, int) and ttl > 0 for ttl in fake_redis.lock_ttls)


def test_a_failed_call_clears_the_flight(fake_redis):
    attempts = []

    @cached_redis(ttl=60)
    async def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("upstream is down")
        return {"ok": True}

    with pytest.raises(RuntimeError):
        run(lambda: flaky())

    assert cache_module._flights == {}
    assert fake_redis.locks == {}, "the lock was not released"
    assert run(lambda: flaky()) == {"ok": True}


def test_a_request_waits_for_a_lock_held_by_another_replica(fake_redis, monkeypatch):
    """A replica that did not take the lock waits for the value the other stores."""
    monkeypatch.setattr(cache_module, "_LOCK_POLL_SECONDS", 0.005)
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"name": "upstream"}

    run(lambda: fetch())
    age_stored_entry(fake_redis)
    key = next(iter(fake_redis.store))

    async def scenario():
        assert await fake_redis.acquire_lock(f"lock:{key}", "other-replica", 30)
        waiting = asyncio.create_task(fetch())
        await asyncio.sleep(0.02)
        assert not waiting.done(), "it did not wait for the other replica"
        fake_redis.store[key] = json.dumps({"t": time.time(), "v": {"name": "remote"}})
        fake_redis.locks.clear()
        return await waiting

    assert asyncio.run(scenario()) == {"name": "remote"}
    assert len(calls) == 1, "the waiting replica called the upstream too"
    assert cache_module._flights == {}


def test_a_request_takes_over_when_the_other_replica_fails(fake_redis, monkeypatch):
    """A released lock with no stored value lets the waiter fetch the data itself."""
    monkeypatch.setattr(cache_module, "_LOCK_POLL_SECONDS", 0.005)
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"ok": True}

    run(lambda: fetch())
    key = next(iter(fake_redis.store))
    fake_redis.store.clear()

    async def scenario():
        assert await fake_redis.acquire_lock(f"lock:{key}", "other-replica", 30)
        waiting = asyncio.create_task(fetch())
        await asyncio.sleep(0.02)
        fake_redis.locks.clear()  # the other replica failed and let go
        return await waiting

    assert asyncio.run(scenario()) == {"ok": True}
    assert len(calls) == 2
    assert fake_redis.locks == {}


@pytest.fixture
def clean_stats(monkeypatch):
    """Each stats test starts from zero, whatever the other tests counted."""
    stats = dict.fromkeys(cache_module._redis_stats, 0)
    monkeypatch.setattr(cache_module, "_redis_stats", stats)
    return cache_module.cache_stats


def test_a_fresh_cache_hit_counts_as_a_hit(fake_redis, clean_stats):
    @cached_redis(ttl=60)
    async def fetch():
        return {"ok": True}

    run(lambda: fetch())
    run(lambda: fetch())

    stats = clean_stats()
    assert stats["hits"] == 1
    assert stats["fresh"] == 1
    assert stats["coalesced"] == 0
    assert stats["hit_rate"] == 0.5


def test_shared_in_process_calls_are_coalesced_not_hits(fake_redis, clean_stats):
    @cached_redis(ttl=60)
    async def fetch():
        await asyncio.sleep(0.01)
        return {"ok": True}

    assert asyncio.run(burst(fetch)) == [{"ok": True}] * 5

    stats = clean_stats()
    assert stats["hits"] == 0
    assert stats["fresh"] == 1
    assert stats["coalesced"] == 4
    assert stats["hit_rate"] == 0.0


def test_a_lock_waiter_is_coalesced_not_a_hit(fake_redis, clean_stats, monkeypatch):
    """A replica that waits for another replica's stored value did not hit a
    warm cache, so hit_rate must not count it as one."""
    monkeypatch.setattr(cache_module, "_LOCK_POLL_SECONDS", 0.005)

    @cached_redis(ttl=60)
    async def fetch():
        return {"name": "upstream"}

    run(lambda: fetch())
    age_stored_entry(fake_redis)
    key = next(iter(fake_redis.store))
    monkeypatch.setattr(cache_module, "_redis_stats", dict.fromkeys(cache_module._redis_stats, 0))

    async def scenario():
        assert await fake_redis.acquire_lock(f"lock:{key}", "other-replica", 30)
        waiting = asyncio.create_task(fetch())
        await asyncio.sleep(0.02)
        fake_redis.store[key] = json.dumps({"t": time.time(), "v": {"name": "remote"}})
        fake_redis.locks.clear()
        return await waiting

    assert asyncio.run(scenario()) == {"name": "remote"}
    stats = clean_stats()
    assert stats["hits"] == 0
    assert stats["fresh"] == 0
    assert stats["coalesced"] == 1
    assert stats["hit_rate"] is None


def test_the_lock_life_covers_the_longest_upstream_call():
    """The lock must last longer than the timeout and retries of one call."""
    from app.cache import _lock_ttl_seconds

    # Defaults: 3 attempts of 20 s plus 0.4 s and 0.8 s of backoff = 61.2 s.
    assert _lock_ttl_seconds(20.0, 2) == 77
    assert _lock_ttl_seconds(5.0, 0) == 7
    assert _lock_ttl_seconds(20.0, 0) < _lock_ttl_seconds(20.0, 2)
    assert _lock_ttl_seconds(40.0, 2) < _lock_ttl_seconds(60.0, 2)
    assert cache_module._LOCK_TTL_SECONDS == _lock_ttl_seconds(
        cache_module.settings.http_timeout, cache_module.settings.http_retries
    )
    assert isinstance(cache_module._LOCK_TTL_SECONDS, int)


def test_a_stuck_lock_is_ignored_after_its_life_ends(fake_redis, monkeypatch):
    """A replica that died holding the lock must not block requests forever."""
    monkeypatch.setattr(cache_module, "_LOCK_POLL_SECONDS", 0.005)
    monkeypatch.setattr(cache_module, "_LOCK_TTL_SECONDS", 0.02)
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"ok": True}

    run(lambda: fetch())
    key = next(iter(fake_redis.store))
    fake_redis.store.clear()

    async def scenario():
        assert await fake_redis.acquire_lock(f"lock:{key}", "dead-replica", 30)
        return await fetch()

    assert asyncio.run(scenario()) == {"ok": True}
    assert len(calls) == 2
    assert fake_redis.locks == {"lock:" + key: "dead-replica"}, "it released a lock it never held"


def test_waiting_requests_share_a_failed_upstream_call(fake_redis):
    """An outage must not make each waiting request try the upstream again."""
    calls = []

    @cached_redis(ttl=60)
    async def broken():
        calls.append(1)
        await asyncio.sleep(0.01)
        raise RuntimeError("upstream is down")

    async def scenario():
        return await asyncio.gather(*(broken() for _ in range(5)), return_exceptions=True)

    results = asyncio.run(scenario())

    assert len(calls) == 1, "waiting requests retried the failed upstream call"
    assert all(isinstance(result, RuntimeError) for result in results)
    assert cache_module._flights == {}


def test_a_cancelled_waiter_does_not_cancel_the_shared_call(fake_redis):
    """Cancelling one waiting request must not break the other waiters."""
    calls = []
    started = asyncio.Event()

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        started.set()
        await asyncio.sleep(0.05)
        return {"ok": True}

    async def scenario():
        leader = asyncio.create_task(fetch())
        await started.wait()
        cancelled = asyncio.create_task(fetch())
        other = asyncio.create_task(fetch())
        await asyncio.sleep(0)
        cancelled.cancel()
        results = await asyncio.gather(leader, other)
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        return results

    assert asyncio.run(scenario()) == [{"ok": True}, {"ok": True}]
    assert len(calls) == 1, "a cancelled waiter started its own upstream call"
    assert cache_module._flights == {}


def test_a_cancelled_caller_lets_a_waiter_take_over(fake_redis):
    """If the upstream caller is cancelled, a waiter retries instead of hanging."""
    calls = []
    started = asyncio.Event()

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        if len(calls) == 1:
            started.set()
            await asyncio.sleep(10)
        return {"ok": True}

    async def scenario():
        leader = asyncio.create_task(fetch())
        await started.wait()
        waiter = asyncio.create_task(fetch())
        await asyncio.sleep(0)
        leader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await leader
        return await waiter

    assert asyncio.run(scenario()) == {"ok": True}
    assert len(calls) == 2
    assert cache_module._flights == {}


def test_waiting_requests_share_the_stale_value_when_the_upstream_fails(fake_redis):
    attempts = []

    @cached_redis(ttl=60)
    async def flaky():
        attempts.append(1)
        if len(attempts) > 1:
            await asyncio.sleep(0.01)
            raise HTTPException(status_code=502, detail="upstream is down")
        return {"name": "gbif"}

    run(lambda: flaky())
    age_stored_entry(fake_redis)

    assert asyncio.run(burst(flaky)) == [{"name": "gbif"}] * 5
    assert len(attempts) == 2, "waiting requests retried the failed upstream call"


def test_an_entry_written_by_an_older_version_is_refetched(fake_redis):
    """Values stored before the envelope format are not mistaken for data."""
    calls = []

    @cached_redis(ttl=60)
    async def fetch():
        calls.append(1)
        return {"ok": True}

    run(lambda: fetch())
    key = next(iter(fake_redis.store))
    fake_redis.store[key] = json.dumps({"ok": "legacy shape, no timestamp"})

    assert run(lambda: fetch()) == {"ok": True}
    assert len(calls) == 2
