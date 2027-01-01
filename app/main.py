from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app import clients, database, log_privacy, monitoring, telemetry
from app.config import settings
from app.rate_limiter import limiter
from app.redis_db import close_redis, init_redis
from app.routers import (
    analytics,
    beaches,
    checklist,
    endemic,
    marine,
    measurements,
    meta,
    occurrences,
    protected_areas,
    species,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log_privacy.setup()

DESCRIPTION = """
Open API aggregating biodiversity data for **Cape Verde**.
Data belongs to the upstream providers; see `/v1/sources` for licences and
please cite them in anything you build.

The contract version is `v1` (sent as the `X-API-Version` response header).
Breaking changes go to a new path prefix; see `docs/API_VERSIONING.md` for the
deprecation policy.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    telemetry.setup()
    try:
        app.state.database = await database.open_database()
        try:
            await init_redis()
            await clients.startup()
            try:
                yield
            finally:
                await clients.shutdown()
                await close_redis()
        finally:
            await app.state.database.close()
    finally:
        await telemetry.shutdown()


def _handle_rate_limit(request: Request, exc: Exception) -> Response:
    """FastAPI types exception handlers with `Exception`, while slowapi's
    handler expects `RateLimitExceeded`. FastAPI only calls it for that type."""
    return _rate_limit_exceeded_handler(request, cast(RateLimitExceeded, exc))


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    description=DESCRIPTION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    contact={"name": "cv-biodiv-open-data-api", "url": "https://github.com/thypirate/biodiv-cv"},
    license_info={"name": "MIT"},
)

# App level rate-limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _handle_rate_limit)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


_HTTP_METHODS = {"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"}


# FastAPI does not set a route for its own pages, nor for a CORS preflight. These
# paths are constants, so they hold nothing that a visitor typed.
_FIXED_PATHS = {"/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def _record_response(request: Request, method: str, status: int) -> None:
    """Log the response and describe it on the server span. The route is known
    only after routing, and the path of an unknown one is not recorded."""
    path = request.scope["path"]
    route = getattr(request.scope.get("route"), "path", None)
    if route is None:
        route = path if path in _FIXED_PATHS else "unmatched"
    log_privacy.log_request(method, route, status)
    if path == "/health":
        return  # it has no span
    telemetry.rename(f"{method} {route}")
    telemetry.set_attribute("http.route", route)
    telemetry.set_attribute("http.response.status_code", status)


@app.middleware("http")
async def monitor_and_version(request: Request, call_next):
    """Log each request and trace it, except for the span of a health check;
    `_monitor_and_version` does the rest."""
    method = request.method if request.method in _HTTP_METHODS else "_OTHER"
    if request.scope["path"] == "/health":
        try:
            response = await _monitor_and_version(request, call_next)
        except Exception:
            _record_response(request, method, 500)
            raise
        _record_response(request, method, response.status_code)
        return response
    with telemetry.span(method, "server", headers=request.headers):
        telemetry.set_attribute("http.request.method", method)
        try:
            response = await _monitor_and_version(request, call_next)
        except Exception:
            _record_response(request, method, 500)
            raise
        _record_response(request, method, response.status_code)
        if response.status_code >= 500:
            telemetry.mark_failed(str(response.status_code))
        return response


async def _monitor_and_version(request: Request, call_next):
    """Add the contract version header and count each non-health response.

    An unhandled exception is counted as a 5xx before it is re-raised, so the
    error rate includes failures that never become a normal response.
    """
    counted = request.scope["path"] != "/health"
    try:
        response = await call_next(request)
    except Exception:
        if counted:
            monitoring.record_request(500)
        raise
    response.headers["X-API-Version"] = settings.api_version
    if counted:
        monitoring.record_request(response.status_code)
    return response

app.include_router(meta.router)
app.include_router(species.router)
app.include_router(occurrences.router)
app.include_router(protected_areas.router)
app.include_router(beaches.router)
app.include_router(measurements.router)
app.include_router(checklist.router)
app.include_router(endemic.router)
app.include_router(marine.router)
app.include_router(analytics.router)


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@app.get("/", include_in_schema=False)
@limiter.exempt
async def root():
    index = STATIC_DIR / "index.html"
    if index.is_file():
        return FileResponse(index)
    return RedirectResponse("/docs")


@app.get("/dashboard", include_in_schema=False)
@limiter.exempt
async def dashboard():
    page = STATIC_DIR / "dashboard.html"
    if page.is_file():
        return FileResponse(page)
    return RedirectResponse("/docs")
