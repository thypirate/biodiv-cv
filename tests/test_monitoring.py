"""Tests for monitoring counters in /health: request error rates and upstream
failures since boot. Health probes themselves are not counted.
"""

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from app import clients, monitoring
from app.config import settings


def _health(client) -> dict:
    return client.get("/health").json()


def test_health_reports_monitoring_and_api_version(client):
    body = _health(client)
    assert body["status"] == "ok"
    assert body["version"] == settings.version == "1.0.0"
    assert body["api_version"] == settings.api_version == "v1"

    stats = body["monitoring"]
    assert set(stats) == {
        "requests_total",
        "by_status",
        "error_rate",
        "rate_limited",
        "upstream_failures_total",
        "upstream_failures",
    }
    assert set(stats["by_status"]) == {"1xx", "2xx", "3xx", "4xx", "5xx"}
    if stats["requests_total"]:
        expected = round(stats["by_status"]["5xx"] / stats["requests_total"], 3)
    else:
        expected = None
    assert stats["error_rate"] == expected


def test_health_probes_are_not_counted_as_requests(client):
    before = _health(client)["monitoring"]["requests_total"]
    for _ in range(3):
        client.get("/health")
    assert _health(client)["monitoring"]["requests_total"] == before


def test_request_status_classes_and_error_rate(client, monkeypatch):
    from app.sources import inaturalist

    async def failing(*_args, **_kwargs):
        raise HTTPException(status_code=502, detail="iNaturalist failed")

    before = _health(client)["monitoring"]
    assert client.get("/v1/islands").status_code == 200
    assert client.get("/v1/no-such-route").status_code == 404
    monkeypatch.setattr(inaturalist, "observations", failing)
    assert client.get("/v1/observations").status_code == 502

    after = _health(client)["monitoring"]
    assert after["requests_total"] == before["requests_total"] + 3
    assert after["by_status"]["2xx"] == before["by_status"]["2xx"] + 1
    assert after["by_status"]["4xx"] == before["by_status"]["4xx"] + 1
    assert after["by_status"]["5xx"] == before["by_status"]["5xx"] + 1
    assert after["error_rate"] == round(
        after["by_status"]["5xx"] / after["requests_total"], 3
    )


def test_rate_limited_responses_are_counted(client):
    before = _health(client)["monitoring"]
    for _ in range(121):
        response = client.get("/v1/islands")
    assert response.status_code == 429

    after = _health(client)["monitoring"]
    assert after["rate_limited"] == before["rate_limited"] + 1
    assert after["by_status"]["4xx"] >= before["by_status"]["4xx"] + 1


def test_unhandled_exception_is_counted_as_5xx_and_reraised(client, monkeypatch):
    from app import database

    async def boom(_connection):
        raise RuntimeError("boom")

    monkeypatch.setattr(database, "islands", boom)
    before = _health(client)["monitoring"]

    with pytest.raises(RuntimeError, match="boom"):
        client.get("/v1/islands")

    after = _health(client)["monitoring"]
    assert after["by_status"]["5xx"] == before["by_status"]["5xx"] + 1
    assert after["requests_total"] == before["requests_total"] + 1
    assert after["error_rate"] == round(
        after["by_status"]["5xx"] / after["requests_total"], 3
    )


def test_health_probe_exception_is_not_counted(client, monkeypatch):
    """A failing /health probe is still a probe, so it must not add a 5xx."""
    before = _health(client)["monitoring"]

    def boom():
        raise RuntimeError("health failed")

    with monkeypatch.context() as patch:
        patch.setattr(monitoring, "monitoring_stats", boom)
        with pytest.raises(RuntimeError, match="health failed"):
            client.get("/health")

    after = _health(client)["monitoring"]
    assert after["requests_total"] == before["requests_total"]
    assert after["by_status"]["5xx"] == before["by_status"]["5xx"]


def test_user_agent_states_the_release_version():
    assert settings.user_agent.startswith(
        f"cv-biodiv-open-data-api/{settings.version} "
    )


def test_upstream_http_failure_is_counted(client, monkeypatch):
    class FakeResponse:
        status_code = 503

    class FakeClient:
        async def get(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(clients, "client", lambda: FakeClient())
    monkeypatch.setattr(settings, "http_retries", 0)

    before = _health(client)["monitoring"]
    with pytest.raises(HTTPException) as raised:
        asyncio.run(clients.get_json("https://example.test", source="gbif"))
    assert raised.value.status_code == 502

    after = _health(client)["monitoring"]
    assert after["upstream_failures_total"] == before["upstream_failures_total"] + 1
    assert after["upstream_failures"].get("gbif", 0) == (
        before["upstream_failures"].get("gbif", 0) + 1
    )


def test_upstream_timeout_is_counted(client, monkeypatch):
    class FakeClient:
        async def get(self, *_args, **_kwargs):
            raise httpx.ConnectTimeout("timeout")

    monkeypatch.setattr(clients, "client", lambda: FakeClient())
    monkeypatch.setattr(settings, "http_retries", 0)

    before = _health(client)["monitoring"]
    with pytest.raises(HTTPException) as raised:
        asyncio.run(clients.get_json("https://example.test", source="obis"))
    assert raised.value.status_code == 504

    after = _health(client)["monitoring"]
    assert after["upstream_failures"].get("obis", 0) == (
        before["upstream_failures"].get("obis", 0) + 1
    )
    assert after["upstream_failures_total"] == before["upstream_failures_total"] + 1


def test_not_found_upstream_is_not_a_failure(client, monkeypatch):
    class FakeResponse:
        status_code = 404
        content = b""

    class FakeClient:
        async def get(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(clients, "client", lambda: FakeClient())
    before = _health(client)["monitoring"]
    assert asyncio.run(clients.get_json("https://example.test", source="worms")) is None

    after = _health(client)["monitoring"]
    assert after["upstream_failures_total"] == before["upstream_failures_total"]


def test_monitoring_stats_are_zero_before_any_request(monkeypatch):
    """A fresh process reports zeroes, not nulls, and a null error rate."""
    from collections import Counter

    monkeypatch.setattr(monitoring, "_requests", Counter())
    monkeypatch.setattr(monitoring, "_upstream_failures", Counter())
    monkeypatch.setattr(monitoring, "_rate_limited", 0)

    stats = monitoring.monitoring_stats()
    assert stats["requests_total"] == 0
    assert stats["by_status"] == {
        "1xx": 0, "2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0,
    }
    assert stats["error_rate"] is None
    assert stats["upstream_failures"] == {}
    assert stats["upstream_failures_total"] == 0
