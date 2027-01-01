# CLAUDE.md

@AGENTS.md

The import above loads the shared safety rules. Edit them in `AGENTS.md`, not here.

Read `handoff.md` first and keep it updated. The rules are under "Handoff" in `AGENTS.md`.

Your role is to plan. Freebuff, OpenCode or Copilot implements; the handoff names which one. Do not implement unless I ask you directly. Codex refines and reviews. The steps are under "Workflow" in `AGENTS.md`.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
uv sync                              # install deps (creates .venv)
uv run main.py                       # dev server with reload at http://127.0.0.1:8000
uv run pytest                        # run the whole suite
uv run pytest tests/test_routes.py   # one file
uv run pytest -k resolve             # tests matching an expression
uv run uvicorn app.main:app          # run without the reload wrapper
```

Interactive docs at `/docs`, OpenAPI at `/openapi.json`. Ruff is configured (line-length 110, py311) but not wired into CI; CI only runs `uv run pytest` (see `.github/workflows/deploy.yml`).

## Architecture

A read-only FastAPI service that aggregates public biodiversity data for Cape Verde. Local/reference data is queried from a packaged SQLite database opened read-only by the API; live biodiversity data comes from upstream APIs. Redis is required at startup in production and is the only cache for upstream responses. The service has no writable application state, user database, or mutation endpoints.

**Request flow:** `routers/` (HTTP shape, validation, filtering) → `sources/` (one module per upstream: gbif, inaturalist, wikipedia, obis, worms) → `clients.get_json` (the single shared `httpx.AsyncClient`). Routers must not call `httpx` directly.

**One cache layer** (`app/cache.py`), keyed by a SHA1 of the function's args: `@cached_redis(ttl=)`, used by every `sources/` function. It is **read-through with a stale-if-error fallback**. Fresh values are served from Redis; expired values are refreshed and retained for `ttl * cache_fallback_factor` (default 12×) for upstream-error fallback. Writes are fire-and-forget envelopes `{"t": stored_at, "v": value}`. Redis is required at production startup; an individual Redis command failure after startup is logged and that request goes to the upstream without another cache. `cache_stats()` reports `hits`, `fresh`, `writes`, `fallbacks`, `errors`, and `hit_rate`.

**Graceful degradation is the core design principle:**

- Redis is required in deployment; `redis_db.init_redis()` fails startup if the initial connection cannot be established. Tests set `CVBIO_TESTING=true` and use the explicit test-only bypass.
- Upstream failures in `clients.get_json` surface as `HTTPException` 502/504 (never a bare 500), with bounded exponential-backoff retries on 429/5xx/timeouts.
- `clients.optional(awaitable)` swallows that `HTTPException` and returns `None`, so _enrichment_ sources (Wikipedia summary, IUCN status, iNaturalist counts) can fail without taking down the whole response. Endpoints fan out to multiple sources with `asyncio.gather` and merge whatever came back — see `species._build_detail`.

**Reference vs. live data:** Islands, beaches, protected areas, local datasets, taxa, and measurements are served from read-only SQLite. JSON files are build inputs, not route loaders. **Beaches are generated, not hand-edited**: `data-src/beaches/beaches.json` is the compiled source, with each beach citing its naming sources and coordinate precision. `uv run scripts/refresh_beaches.py` projects it into `app/data/beaches.json` and `app/data/beach_sources.json`, which the SQLite builder imports. Each beach ID is pinned in the source; the generator refuses missing/repeated IDs and silent drops. Protected areas are the 47 official INGT areas. The fields and the `marine` filter that only WDPA could fill stay in the v1 contract, always null or empty. **Do not serve or bundle Protected Planet (WDPA/WDPCA) data without written permission from UNEP-WCMC.** Its terms ban redistribution. Regenerate the bundled input with `uv run scripts/refresh_protected_areas.py`.
**Local data** (`data-src/local/` → `app/data/local/`): Cabo Verde data that exists outside GBIF/iNaturalist/IUCN — a legal species list, national statistics, NGO monitoring reports. One directory per dataset, each with a `datasets.csv` stating provenance plus `taxa.csv` (checklists, legal lists) and/or `measurements.csv` (aggregates from reports: counts, rates, totals attached to a place, a period and a group, which is what reports actually publish). Those CSVs are the source of truth and are meant to be read in a PR. `uv run scripts/build_local_seed.py` validates them against `LocalDataset`/`ChecklistTaxon`/`Measurement` in `schemas.py`, resolves GBIF backbone keys (and, with `--inat`, iNaturalist ids) **at build time** so requests never depend on an upstream being up, and writes `app/data/local/*.json`. Those resolutions live in **`data-src/local/gbif_matches.csv`, which is committed**: it is a build input, not a by-product. It used to be a gitignored cache under `scripts/.cache/`, so `--offline` on a fresh clone produced a seed with every `gbif_usage_key` silently missing — 975 species links gone, exit code 0 — and a contributor fixing one typo would have shipped that. The build now refuses to write if a name in the seed has no row in that table, or if it would carry fewer keys than the table holds, and `--offline` reproduces the committed seed byte for byte. Only a genuinely new name needs the network; resolve it with one online run and commit the new rows. It fails the build on an unknown `measurement_type` (vocabulary in `data-src/local/measurement_types.txt`), `island_id`, `location_id` or `dataset_id`; an unresolvable name is not fatal, it is written with `gbif_match_type: NONE` and listed by `--report`. Three PDF sources have their own extractors (`scripts/extract_decreto_8_2022.py`, `scripts/extract_ine_2016.py`, `scripts/extract_romeiras_2015.py`), all needing `--with pdfplumber`. Each checks itself against a figure its own source states — INE's printed table totals, the shares in the Romeiras abstract — and refuses to write the CSV when they disagree. Those extractors **rewrite their CSV on every run**, so hand fixes go in that dataset's `corrections.csv` (keyed by `source_page` + `scientific_name`, with a `note` per row); the extractor applies them last and reports any that no longer match.

`/v1/measurements` (island, species, type, year, dataset filters), `/v1/checklist` (island, endemic, status, dataset, kingdom, q), their detail/type/status routes, and `SpeciesDetail.national_protection` query SQLite. Local pages preserve dataset provenance and set `retrieved_at` from the matched datasets, falling back to the freshest database dataset for an empty result. National listings remain separate from GBIF's global IUCN category; conflicting source categories are not merged. Keep source names verbatim, retain per-row provenance, never ingest unsupported figures from broken source links, and never sum a report's own totals with its parts.

**`retrieved_at`** (on every `Page[T]`) is when the data was obtained, never request time. Live data uses the `_retrieved_at` stamped by `clients.get_json` and retained in Redis. Local SQLite pages report the latest `retrieved_at` for datasets in the result, falling back to the freshest database dataset for an empty page. Every new paginated route must set it.

**HATEOAS:** Species and occurrence responses carry a HAL-style `_links` object built in `app/links.py`. Reference collections (islands, sources, beaches) are leaves and stay plain. When adding fields to `Species`/`Occurrence`, keep the link builders in sync.

**Rate limiting** (`app/rate_limiter.py`): slowapi with a global default (`120/minute`) and tighter per-route limits (`20/minute`) for expensive routes. Production rate limits use required Redis with no in-memory fallback; test mode uses in-memory storage. **The key is `client_ip`, not `get_remote_address`**: `X-Forwarded-For` is trusted only when the peer is in `CVBIO_TRUSTED_PROXIES`, and only its last entry is used. The live site has two proxies in front, Cloudflare and then Railway's edge, so that entry is a proxy and not the visitor. `CVBIO_CLIENT_IP_HEADER` names the header to use first, also only from a trusted peer. On Railway, set `CVBIO_TRUSTED_PROXIES="*"`, because the container is reachable only through Railway's edge, and `CVBIO_CLIENT_IP_HEADER="X-Real-IP"`, which that edge overwrites on every public request. Never use `CF-Connecting-IP`; it can be forged, and the settings refuse it. Uvicorn does not enable proxy-header rewriting. `/health` and `/` are exempt; `limiter.reset()` is called between tests.

**Tracing** (`app/telemetry.py`, the only module that imports `opentelemetry`): off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is a real environment variable, and always off in test mode. Our own spans cover the request (`monitor_and_version`, not `/health`), each `cached_redis` call and each `get_json` call. Do not add the automatic instrumentation packages: they record URLs and client details. **Never record** query strings, raw paths, IP addresses, user agents, cache keys, function arguments, exception messages or stack traces. `tests/test_telemetry.py` pins the exact attributes. Always pass `source=` to `get_json`, because it names the span.

**Logs** (`app/log_privacy.py`): what a visitor typed must not reach the logs at the default log level. The API writes its own request line with the route template, for example `GET /v1/marine/species/{name} 200`, in place of uvicorn's access log. Exceptions are logged with their traceback and class but without their message. Never log a path, a query string, an upstream URL or an exception message. Do not run uvicorn with `--log-level trace`: it logs whole requests.

**Config** (`app/config.py`): pydantic-settings, env prefix `CVBIO_`, reads `.env`. A single `settings` singleton is imported everywhere. `cors_origins` accepts either a JSON list or a plain comma-separated string.

## Project Boundaries

### In scope

- **Aggregating and attributing upstream data** for Cape Verde — GBIF/iNaturalist/Wikipedia/OBIS/WoRMS are merged and served with provenance intact. Keep `/v1/sources` and per-payload `source`/`license` fields accurate when adding a source; never claim or relicense.
- **Read-only `GET` endpoints** over that data (CORS `allow_methods=["GET"]`).
- **Best-effort enrichment.** A failing Wikipedia/IUCN/iNaturalist call must degrade to a partial response (via `clients.optional`), never a hard failure. Only the primary GBIF lookup for a route is allowed to 404/502.
- **Bundled reference data** for protected areas and beaches (`app/data/*.json`), so they work without any live source. Regenerate seeds with the scripts rather than hand-editing.

### Out of scope

- **Writable persistence or user state.** SQLite is the read-only runtime store for bundled local/reference data; the API has no sessions, auth, or write endpoints. Redis is the required and only upstream-response cache, never a source of truth. Source CSV/JSON files remain build inputs. The app requires both SQLite and Redis at startup in production.
- **Mutating endpoints.** No `POST`/`PUT`/`DELETE`.
- **Anything beyond Cape Verde.** Scope is fixed to `country_code="CV"` / the iNaturalist place id in `config.py`. It is not a general-purpose biodiversity API.
- **Background work.** No workers, schedulers, or cross-request shared mutable state beyond the caches. Single process per replica; scale horizontally by replica.

## Conventions

- All source/client code is `async`; use `await clients.get_json(...)`, not `httpx` directly.
- Every GBIF occurrence query uses the shared `PRESENT_IN_CV` parameters to exclude survey absences.
- New upstream integration = a new module in `app/sources/` whose fetch functions are wrapped in `@cached_redis` and pass a `source=` label to `get_json` (used in error messages).
- Response shapes are pydantic models in `app/schemas.py`; `Page[T]` is the generic paginated envelope.
- Deployment is Docker (`Dockerfile`) on Railway, one process per replica. Deploy settings live in the Railway dashboard: health check `/health` with a 60 s timeout, restart on failure (10 tries), 1 replica.
- `db/example_seed.py` builds the SQLite runtime database from bundled inputs and verifies it before replacing the output. The Dockerfile generates it at image-build time at `/app/db/cvbio.sqlite3`; `app/database.py` opens it read-only and validates its schema version during startup. For the standard Railway deployment, leave `CVBIO_SQLITE_PATH` unset and do not mount a volume. Set that variable only when the database is actually packaged or mounted at the custom path. Redis is a separate required production service for upstream caching and rate-limit storage.
