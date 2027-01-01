"""What a visitor searches for must not reach the logs."""

import asyncio
import gc
import io
import logging
import sys
import traceback

import httpx
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ResponseError

from app import clients, log_privacy, redis_db, telemetry
from app.config import settings
from app.main import app
from app.schemas import Species
from app.sources import worms

MARKER = "private-marker-7f3a"


@pytest.fixture
def logs(caplog):
    """Everything logged at INFO and above, the request lines included."""
    log_privacy.access_log.addHandler(caplog.handler)
    # The test client logs its own requests. It is not part of the app.
    caplog.set_level(logging.WARNING, logger="httpx2")
    caplog.set_level(logging.INFO)
    yield caplog
    log_privacy.access_log.removeHandler(caplog.handler)


@pytest.fixture
def no_marine_match(monkeypatch):
    async def no_match(_name):
        return None

    monkeypatch.setattr(worms, "match_name", no_match)


def test_upstream_urls_are_not_logged(logs, monkeypatch):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})))
    monkeypatch.setattr(clients, "client", lambda: http)
    asyncio.run(clients.get_json("https://api.example.test/search", params={"q": MARKER}))
    assert MARKER not in logs.text


def test_upstream_exception_message_is_not_logged(logs, monkeypatch):
    def fail(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    http = httpx.AsyncClient(transport=httpx.MockTransport(fail))
    monkeypatch.setattr(clients, "client", lambda: http)
    monkeypatch.setattr(settings, "http_retries", 0)
    with pytest.raises(clients.HTTPException):
        asyncio.run(clients.get_json("https://api.example.test/s", params={"q": MARKER}, source="GBIF"))
    assert "GBIF unreachable: ConnectError" in logs.text
    assert MARKER not in logs.text


@pytest.mark.parametrize(
    ("path", "line"),
    [
        (f"/v1/occurrences?limit={MARKER}", "GET /v1/occurrences 422"),
        (f"/v1/marine/species/{MARKER}", "GET /v1/marine/species/{name} 404"),
        (f"/v1/islands/{MARKER}", "GET /v1/islands/{island_id} 404"),
        (f"/{MARKER}", "GET unmatched 404"),
        ("/health", "GET /health 200"),
        ("/docs", "GET /docs 200"),
        (f"/docs%3F{MARKER}", "GET unmatched 404"),
        (f"/health%23{MARKER}", "GET unmatched 404"),
        ("/openapi.json", "GET /openapi.json 200"),
    ],
)
def test_request_line_shows_the_route_only(client, logs, no_marine_match, path, line):
    client.get(path)
    assert line in logs.messages
    assert MARKER not in logs.text


def test_rate_limited_request_does_not_log_the_path(client, logs, no_marine_match):
    for _ in range(21):
        response = client.get(f"/v1/marine/species/{MARKER}")
    assert response.status_code == 429
    assert "GET /v1/marine/species/{name} 429" in logs.messages
    assert MARKER not in logs.text


def test_uvicorn_access_log_is_replaced(logs):
    logging.getLogger("uvicorn.access").info('%s - "%s %s"', "192.0.2.1", "GET", f"/x?q={MARKER}")
    assert MARKER not in logs.text


def test_exception_is_logged_without_its_message(logs, monkeypatch):
    """Species refuses the value, and pydantic quotes it in the message."""

    async def malformed(_name):
        try:
            Species(gbif_key=1, scientific_name={"bad": MARKER})
        except ValueError as exc:
            raise RuntimeError(MARKER) from exc

    monkeypatch.setattr(worms, "match_name", malformed)
    with TestClient(app) as http, pytest.raises(Exception) as raised:
        http.get("/v1/marine/species/x")
    exc = raised.value
    assert MARKER in "".join(traceback.format_exception(exc))  # the danger is real
    group = ExceptionGroup(MARKER, [exc])
    for logged in (exc, group):
        logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=logged)
    assert "ValidationError (message not logged)" in logs.text
    assert "builtins.RuntimeError (message not logged)" in logs.text
    assert "in malformed" in logs.text
    assert "GET /v1/marine/species/{name} 500" in logs.messages
    assert MARKER not in logs.text


def test_unwritable_log_does_not_print_the_exception(monkeypatch):
    class BrokenPipe(io.StringIO):
        def write(self, _text):
            raise BrokenPipeError

    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(log_privacy.access_log.handlers[0], "stream", BrokenPipe())
    try:
        raise ValueError(MARKER)
    except ValueError:
        log_privacy.log_request("GET", "/v1/islands", 500)
    assert stderr.getvalue() == ""


def test_broken_log_handler_does_not_break_a_request(client, monkeypatch):
    def fail(_record):
        raise OSError

    monkeypatch.setattr(log_privacy.access_log.handlers[0], "emit", fail)
    assert client.get("/health").status_code == 200
    assert client.get("/v1/islands").status_code == 200


def test_failed_background_task_does_not_log_its_exception(logs):
    async def fail():
        raise ValueError(MARKER)

    async def forget():
        task = asyncio.create_task(fail())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        del task
        gc.collect()

    asyncio.run(forget())
    assert "Task exception was never retrieved" in logs.text
    assert "builtins.ValueError (message not logged)" in logs.text
    assert MARKER not in logs.text


def test_redis_error_message_is_not_logged(logs, monkeypatch):
    class Failing:
        async def set(self, *_args, **_kwargs):
            raise ResponseError(MARKER)

    monkeypatch.setattr(redis_db, "redis", Failing())
    asyncio.run(redis_db.set_cache("key", "value", 60))
    assert "Redis SET key failed: ResponseError" in logs.text
    assert MARKER not in logs.text


def test_failing_health_check_is_logged(logs, monkeypatch):
    def broken():
        raise RuntimeError

    monkeypatch.setattr("app.routers.meta.cache_stats", broken)
    with TestClient(app, raise_server_exceptions=False) as http:
        assert http.get("/health").status_code == 500
    assert "GET /health 500" in logs.messages


def test_health_preflight_leaves_the_current_span_alone(client, logs, monkeypatch):
    renamed = []
    monkeypatch.setattr(telemetry, "rename", renamed.append)
    client.options("/health", headers={"Origin": "https://x.test", "Access-Control-Request-Method": "GET"})
    assert "OPTIONS /health 200" in logs.messages
    assert renamed == []
