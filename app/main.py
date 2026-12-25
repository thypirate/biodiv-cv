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

from app import clients, database, monitoring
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


@app.middleware("http")
async def monitor_and_version(request: Request, call_next):
    """Add the contract version header and count each non-health response.

    An unhandled exception is counted as a 5xx before it is re-raised, so the
    error rate includes failures that never become a normal response.
    """
    try:
        response = await call_next(request)
    except Exception:
        if request.url.path != "/health":
            monitoring.record_request(500)
        raise
    response.headers["X-API-Version"] = settings.api_version
    if request.url.path != "/health":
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
