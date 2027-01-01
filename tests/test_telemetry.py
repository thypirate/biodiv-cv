"""Tests for app/telemetry.py and its three hooks. Nothing here uses the network."""

import asyncio
import json
import logging
import threading
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import NoOpTracer, SpanKind, StatusCode

from app import cache, clients, telemetry
from app.config import settings
from app.main import app
from app.sources import gbif

MARKER = "private-marker-7f3a"
TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
PARENT_ID = "b7ad6b7169203331"


@pytest.fixture
def spans(monkeypatch):
    """Collect finished spans in memory; call it to read them."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_tracer", provider.get_tracer("test"))
    # The app lifespan puts the no-op tracer back when it ends, which is fine.
    return exporter.get_finished_spans


@pytest.fixture
def upstream(monkeypatch):
    """Answer upstream calls with the given replies; the last one repeats."""

    def install(*replies):
        queue = list(replies)

        def handler(request):
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(reply, Exception):
                raise reply
            return httpx.Response(reply, json={"results": [], "count": 0})

        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(clients, "client", lambda: http)

        async def no_wait(_seconds):
            return None

        monkeypatch.setattr(clients.asyncio, "sleep", no_wait)

    return install


@pytest.fixture
def store(monkeypatch):
    """A dict in place of Redis."""
    data = {}

    async def get_cache(key):
        return data.get(key)

    async def set_cache(key, value, ttl=None):
        data[key] = value
        return True

    monkeypatch.setattr(cache, "get_cache", get_cache)
    monkeypatch.setattr(cache, "set_cache", set_cache)
    return data


def by_kind(finished, kind):
    return [s for s in finished if s.kind is kind]


def server_span(finished):
    (span,) = by_kind(finished, SpanKind.SERVER)
    return span


# --- setup and shutdown ----------------------------------------------------


def test_off_without_an_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setattr(settings, "testing", False)
    telemetry.setup()
    assert telemetry._provider is None
    assert isinstance(telemetry._tracer, NoOpTracer)


def test_off_in_test_mode_even_with_an_endpoint(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    telemetry.setup()
    assert telemetry._provider is None


def test_on_with_an_endpoint(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.setattr(settings, "testing", False)
    telemetry.setup()
    try:
        resource = telemetry._provider.resource.attributes
        assert resource["service.name"] == "biodiv-cv"
        assert resource["service.version"] == settings.version
    finally:
        asyncio.run(telemetry.shutdown())
    assert telemetry._provider is None


def test_failed_setup_does_not_stop_startup(monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise ValueError(MARKER)

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr("opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter", broken)
    monkeypatch.setattr(settings, "testing", False)
    with caplog.at_level(logging.INFO):
        telemetry.setup()
    assert telemetry._provider is None
    assert "ValueError" in caplog.text
    assert MARKER not in caplog.text


def test_shutdown_does_not_wait_for_a_stuck_provider(monkeypatch):
    release = threading.Event()

    class Stuck:
        def shutdown(self):
            release.wait(10)

    monkeypatch.setattr(telemetry, "_provider", Stuck())
    monkeypatch.setattr(telemetry, "_SHUTDOWN_TIMEOUT_SECONDS", 0.1)
    started = time.monotonic()
    asyncio.run(telemetry.shutdown())
    assert time.monotonic() - started < 2
    release.set()


# --- server spans ----------------------------------------------------------


def test_server_cache_and_upstream_spans_are_nested(client, spans, upstream):
    upstream(200)
    assert client.get("/v1/occurrences").status_code == 200
    finished = spans()
    server = server_span(finished)
    calls = by_kind(finished, SpanKind.CLIENT)
    caches = {s.context.span_id: s for s in by_kind(finished, SpanKind.INTERNAL)}

    assert server.name == "GET /v1/occurrences"
    assert server.parent is None
    assert calls and caches
    assert {s.context.trace_id for s in finished} == {server.context.trace_id}
    assert all(s.parent.span_id == server.context.span_id for s in caches.values())
    assert all(call.parent.span_id in caches for call in calls)


def test_spans_hold_only_the_listed_attributes(client, spans, upstream):
    upstream(200)
    client.get("/v1/occurrences", params={"q": MARKER}, headers={"User-Agent": MARKER})
    finished = spans()
    expected = {
        SpanKind.SERVER: {"http.request.method", "http.route", "http.response.status_code"},
        SpanKind.INTERNAL: {"cvbio.cache.result"},
        SpanKind.CLIENT: {
            "http.request.method",
            "server.address",
            "cvbio.source",
            "cvbio.attempts",
            "http.response.status_code",
        },
    }
    assert {s.kind for s in finished} == set(expected)
    for span in finished:
        assert set(span.attributes) == expected[span.kind], span.name
        assert MARKER not in span.to_json()
    assert by_kind(finished, SpanKind.CLIENT)[0].attributes["server.address"] == "api.gbif.org"


def test_route_template_replaces_the_id(client, spans):
    client.get("/v1/islands/santiago")
    assert server_span(spans()).name == "GET /v1/islands/{island_id}"


def test_unknown_path_is_not_recorded(client, spans):
    assert client.get(f"/{MARKER}").status_code == 404
    span = server_span(spans())
    assert span.name == "GET unmatched"
    assert span.status.status_code is StatusCode.UNSET
    assert MARKER not in span.to_json()


def test_unknown_method_is_not_recorded(client, spans):
    client.request("MADEUP", "/v1/islands")
    span = server_span(spans())
    assert span.attributes["http.request.method"] == "_OTHER"
    assert "MADEUP" not in span.to_json()


def test_health_has_no_span(client, spans):
    client.get("/health")
    assert spans() == ()


def test_valid_traceparent_is_followed_without_tracestate(client, spans):
    client.get(
        "/v1/islands",
        headers={"traceparent": f"00-{TRACE_ID}-{PARENT_ID}-01", "tracestate": f"vendor={MARKER}"},
    )
    span = server_span(spans())
    assert f"{span.context.trace_id:032x}" == TRACE_ID
    assert f"{span.parent.span_id:016x}" == PARENT_ID
    assert MARKER not in span.to_json()


def test_malformed_traceparent_is_ignored(client, spans):
    assert client.get("/v1/islands", headers={"traceparent": MARKER}).status_code == 200
    assert server_span(spans()).parent is None


def test_unhandled_exception_marks_the_span_without_its_message(spans, monkeypatch):
    async def broken(*_args, **_kwargs):
        raise RuntimeError(MARKER)

    monkeypatch.setattr(gbif, "search_occurrences", broken)
    tracer = telemetry._tracer
    with TestClient(app, raise_server_exceptions=False) as http:
        telemetry._tracer = tracer
        assert http.get("/v1/occurrences").status_code == 500
    span = server_span(spans())
    assert span.name == "GET /v1/occurrences"
    assert span.attributes["http.response.status_code"] == 500
    assert span.attributes["error.type"] == "RuntimeError"
    assert span.status.status_code is StatusCode.ERROR
    assert not span.events
    assert MARKER not in span.to_json()


def test_gateway_error_marks_the_server_span(client, spans, upstream):
    upstream(500)
    assert client.get("/v1/occurrences").status_code == 502
    span = server_span(spans())
    assert span.attributes["error.type"] == "502"
    assert span.status.status_code is StatusCode.ERROR


# --- upstream spans --------------------------------------------------------


def call_upstream():
    return asyncio.run(clients.get_json("https://api.example.test/a/b?secret=1", source="GBIF"))


def test_attempts_are_counted(spans, upstream):
    upstream(503, 200)
    call_upstream()
    (span,) = spans()
    assert span.name == "GET GBIF"
    assert span.attributes["cvbio.attempts"] == 2
    assert span.attributes["http.response.status_code"] == 200
    assert span.status.status_code is StatusCode.UNSET


def test_upstream_404_is_not_an_error(spans, upstream):
    upstream(404)
    assert call_upstream() is None
    (span,) = spans()
    assert span.attributes["http.response.status_code"] == 404
    assert span.status.status_code is StatusCode.UNSET


@pytest.mark.parametrize(
    ("reply", "status"), [(500, "502"), (httpx.ConnectTimeout(MARKER), "504")]
)
def test_upstream_failure_is_an_error(spans, upstream, reply, status):
    upstream(reply)
    with pytest.raises(HTTPException):
        call_upstream()
    (span,) = spans()
    assert span.attributes["error.type"] == status
    assert span.status.status_code is StatusCode.ERROR
    assert ("http.response.status_code" in span.attributes) is (reply == 500)
    assert not span.events
    assert MARKER not in span.to_json()


def test_failing_name_match_counts_as_gbif(client, upstream):
    upstream(500)
    before = client.get("/health").json()["monitoring"]["upstream_failures"]
    with pytest.raises(HTTPException):
        asyncio.run(gbif.match_name("Calonectris edwardsii"))
    after = client.get("/health").json()["monitoring"]["upstream_failures"]
    assert after["GBIF"] == before.get("GBIF", 0) + 1
    assert after.get("upstream", 0) == before.get("upstream", 0)


# --- cache spans -----------------------------------------------------------


def results(finished):
    return [s.attributes.get("cvbio.cache.result") for s in finished]


def test_cache_results(spans, store):
    failing = False

    @cache.cached_redis(ttl=60)
    async def fetch():
        await asyncio.sleep(0)  # let the second call arrive
        if failing:
            raise HTTPException(status_code=502, detail=MARKER)
        return {"ok": True}

    async def parallel():
        await asyncio.gather(fetch(), fetch())

    asyncio.run(parallel())
    assert sorted(results(spans())) == ["coalesced", "fresh"]
    asyncio.run(fetch())
    assert results(spans())[-1] == "hit"

    failing = True
    (key,) = store
    store[key] = json.dumps({**json.loads(store[key]), "t": 0})
    asyncio.run(fetch())
    assert results(spans())[-1] == "fallback"
    assert spans()[-1].status.status_code is StatusCode.UNSET

    store.clear()
    with pytest.raises(HTTPException):
        asyncio.run(fetch())
    last = spans()[-1]
    assert last.name == "cache test_telemetry.fetch"
    assert last.attributes == {"cvbio.cache.result": "error", "error.type": "502"}
    assert last.status.status_code is StatusCode.ERROR
    assert MARKER not in last.to_json()


def test_cancelled_call_has_no_error_and_no_result(spans, store):
    @cache.cached_redis(ttl=60)
    async def fetch():
        await asyncio.sleep(30)

    async def cancel():
        task = asyncio.create_task(fetch())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    (span,) = spans()
    assert dict(span.attributes) == {}
    assert span.status.status_code is StatusCode.UNSET
