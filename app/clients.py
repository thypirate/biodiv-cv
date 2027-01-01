from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any, TypeVar

import httpx
from fastapi import HTTPException

from app import monitoring, telemetry
from app.config import settings

log = logging.getLogger("cvbio.http")

T = TypeVar("T")

_client: httpx.AsyncClient | None = None

def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

async def startup() -> None:
    global _client
    _client = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.http_timeout),
        headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
        limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        follow_redirects=True,
    )


async def shutdown() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def client() -> httpx.AsyncClient:
    if _client is None:
        raise RuntimeError("HTTP client not initialised; use the app lifespan")
    return _client


def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _clean(params: dict[str, Any] | None) -> list[tuple[str, str | int | float | bool | None]]:

    if not params:
        return []
    out: list[tuple[str, str | int | float | bool | None]] = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            out.extend((key, _encode(item)) for item in value if item is not None)
        else:
            out.append((key, _encode(value)))
    return out


async def get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    source: str = "upstream",
) -> Any:
    """GET JSON with bounded retries on transient failures.

    Raises HTTPException(502/504) so a failing upstream surfaces as a clear
    gateway error rather than a 500.
    """
    with telemetry.span(f"GET {source}", "client"):
        telemetry.set_attribute("http.request.method", "GET")
        telemetry.set_attribute("server.address", httpx.URL(url).host)
        telemetry.set_attribute("cvbio.source", source)
        return await _get_json(url, params=params, headers=headers, source=source)


async def _get_json(
    url: str,
    *,
    params: dict[str, Any] | None,
    headers: dict[str, str] | None,
    source: str,
) -> Any:
    attempts = settings.http_retries + 1
    last_exc: Exception | None = None

    for attempt in range(attempts):
        telemetry.set_attribute("cvbio.attempts", attempt + 1)
        try:
            response = await client().get(url, params=_clean(params), headers=headers)
        except httpx.TimeoutException as exc:
            last_exc = exc
        except httpx.HTTPError as exc:
            last_exc = exc
        else:
            telemetry.set_attribute("http.response.status_code", response.status_code)
            if response.status_code == 404:
                return None
            if response.status_code < 400:
                # WoRMS answers 204 with no body when a name matches nothing.
                if response.status_code == 204 or not response.content:
                    return None
                data = response.json()
                if isinstance(data, dict):
                    data["_retrieved_at"] = utc_now()
                return data
            if response.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                last_exc = httpx.HTTPStatusError(
                    f"{source} returned {response.status_code}", request=response.request, response=response
                )
            else:
                monitoring.record_upstream_failure(source)
                raise HTTPException(
                    status_code=502,
                    detail=f"{source} returned HTTP {response.status_code}",
                )

        if attempt < attempts - 1:
            await asyncio.sleep(0.4 * (2**attempt))

    # The class only: the message can hold the URL, with the search in it.
    log.warning("%s unreachable: %s", source, type(last_exc).__name__)
    monitoring.record_upstream_failure(source)
    raise HTTPException(status_code=504, detail=f"{source} did not respond in time")


async def optional(awaitable: Awaitable[T]) -> T | None:
    try:
        return await awaitable
    except HTTPException as exc:
        log.warning("optional source unavailable: %s", exc.detail)
        return None
