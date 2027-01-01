"""Optional tracing. This is the only module that imports `opentelemetry`.

Tracing is on only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set, which Railway does
when tracing is turned on for the service. Otherwise every function here does
nothing.

Spans record a short fixed list of attributes. Never record query strings, raw
paths, IP addresses, user agents, cache keys, function arguments, exception
messages or stack traces.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Literal

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.config import settings

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

log = logging.getLogger("cvbio.telemetry")

_EXPORT_TIMEOUT_SECONDS = 5
_SHUTDOWN_TIMEOUT_SECONDS = 5.0
_KINDS = {"server": SpanKind.SERVER, "client": SpanKind.CLIENT, "internal": SpanKind.INTERNAL}

_provider: TracerProvider | None = None
_tracer: trace.Tracer = trace.NoOpTracer()


def setup() -> None:
    """Start exporting spans if an endpoint is configured. Never raises."""
    global _provider, _tracer
    if settings.testing or not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    # This logger prints a badly formatted OTEL_EXPORTER_OTLP_HEADERS in full,
    # and that header holds the token.
    logging.getLogger("opentelemetry.util.re").setLevel(logging.ERROR)
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": os.environ.get("OTEL_SERVICE_NAME") or "biodiv-cv",
                    "service.version": settings.version,
                }
            ),
            shutdown_on_exit=False,  # shutdown() below does it, with a time limit
        )
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=_EXPORT_TIMEOUT_SECONDS)))
        # Kept here, not set as the global provider: that can be set only once.
        _tracer = provider.get_tracer("cvbio")
        _provider = provider
    except Exception as exc:  # noqa: BLE001 - tracing must not stop the API
        # The message could hold a header, so log the class only.
        log.warning("tracing is off: setup failed with %s", type(exc).__name__)
        return
    log.info("tracing is on")


async def shutdown() -> None:
    """Send the remaining spans, waiting a few seconds at most.

    With the collector down, `provider.shutdown()` can take 30 s. It runs in a
    daemon thread, so it cannot hold up the exit of the process either.
    """
    global _provider, _tracer
    provider, _provider, _tracer = _provider, None, trace.NoOpTracer()
    if provider is None:
        return
    thread = threading.Thread(target=provider.shutdown, name="telemetry-shutdown", daemon=True)
    thread.start()
    await asyncio.to_thread(thread.join, _SHUTDOWN_TIMEOUT_SECONDS)
    if thread.is_alive():
        log.warning("tracing did not stop in time; the last spans may be lost")


def _parent(headers: Mapping[str, str] | None) -> Context | None:
    """The caller's trace, from `traceparent` only, so that `tracestate` and
    baggage are not stored. None means: use the current span."""
    if headers is None:
        return None
    traceparent = headers.get("traceparent")
    carrier = {"traceparent": traceparent} if traceparent else {}
    return TraceContextTextMapPropagator().extract(carrier, context=Context())


def _error_type(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    return str(status) if isinstance(status, int) and status >= 500 else type(exc).__name__


@contextmanager
def span(
    name: str,
    kind: Literal["server", "client", "internal"] = "internal",
    headers: Mapping[str, str] | None = None,
) -> Iterator[None]:
    """Time a block of code. An exception marks the span as failed and is
    re-raised. A cancelled request is not a failure."""
    with _tracer.start_as_current_span(
        name,
        context=_parent(headers),
        kind=_KINDS[kind],
        # Both would save the exception message.
        record_exception=False,
        set_status_on_exception=False,
    ):
        try:
            yield
        except Exception as exc:
            mark_failed(_error_type(exc))
            raise


def set_attribute(key: str, value: str | int) -> None:
    """Set a value on the current span."""
    trace.get_current_span().set_attribute(key, value)


def rename(name: str) -> None:
    trace.get_current_span().update_name(name)


def mark_failed(error_type: str) -> None:
    current = trace.get_current_span()
    current.set_attribute("error.type", error_type)
    current.set_status(StatusCode.ERROR)
