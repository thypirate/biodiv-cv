# CLAUDE.md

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

A **stateless** FastAPI service that aggregates public biodiversity data for Cape Verde. It owns no database — every response is either fetched live from an upstream API, served from a cache, or read from bundled seed data. This shapes everything below.

**Request flow:** `routers/` (HTTP shape, validation, filtering) → `sources/` (one module per upstream: gbif, inaturalist, wikipedia, protectedplanet) → `clients.get_json` (the single shared `httpx.AsyncClient`). Routers must not call `httpx` directly.

**One cache layer** (`app/cache.py`), keyed by a SHA1 of the function's args: `@cached_redis(ttl=)`, used by every `sources/` function. It is **read-through with a stale-if-error fallback**. A value inside its `ttl` is served from Redis without touching the upstream; past `ttl` it is stale but retained for `ttl * cache_fallback_factor` (default 12×), and the upstream is retried — only if that fails is the stale value served. Writes go to Redis in a fire-and-forget task, as an envelope `{"t": stored_at, "v": value}`; an entry in any older shape is treated as a miss. This matters most on fan-out endpoints: `/v1/species/top?limit=20` costs 81 upstream calls cold and **0 warm** (2.17s → 0.04s, measured). Redis being unavailable is not an error — every call simply falls through to the upstream. `cache_stats()` reports `hits`, `fresh`, `writes`, `fallbacks`, `errors` and a real `hit_rate`. (An in-process `TTLCache` decorator existed alongside this until it was removed: nothing in `app/` had ever applied it.)

**Graceful degradation is the core design principle:**
- Redis is optional. `redis_db.py` never raises — an unreachable Redis is a degraded mode, not a boot failure. Tests/CI run with `CVBIO_REDIS_ENABLED=false` (set in `tests/conftest.py`).
- Upstream failures in `clients.get_json` surface as `HTTPException` 502/504 (never a bare 500), with bounded exponential-backoff retries on 429/5xx/timeouts.
- `clients.optional(awaitable)` swallows that `HTTPException` and returns `None`, so *enrichment* sources (Wikipedia summary, IUCN status, iNaturalist counts) can fail without taking down the whole response. Endpoints fan out to multiple sources with `asyncio.gather` and merge whatever came back — see `species._build_detail`.

**Reference vs. live data:** Islands are hardcoded in `app/data/reference.py`. Protected areas and beaches are bundled JSON (`app/data/*.json`, loaded via `lru_cache`). **Beaches are generated, not hand-edited**: `data-src/beaches/beaches.json` is the compiled source (every beach cites the sources that name it, with `coord_precision` saying whether the coordinates are the beach or only the nearest settlement), and `uv run scripts/refresh_beaches.py` projects it into `app/data/beaches.json` plus `app/data/beach_sources.json` (which `BEACH_SOURCES` loads). Editing the served file directly is pointless — the next run overwrites it. **Each beach's `id` is pinned in the source**, never derived at build time: an id is a public link, deriving it from the name cannot be stable (two beaches are called Praia do Francês, and whichever came first took the unsuffixed id), and reading the previous output to keep ids stable made the generator depend on its own output, so a hand edit to it became permanent. The script copies the id through, refuses to run on a missing or repeated one, and `--assign-ids` mints ids for newly added beaches (suffixing the island when the name repeats). It also **refuses to write if a served beach is missing from the source** unless `--allow-drop`. Output is deterministic: running it twice, or deleting `app/data/beaches.json` and rebuilding, gives the same file. Beaches whose coordinates nobody has published are served with `coordinates: null` rather than dropped. Protected areas have a live/seed switch: if `CVBIO_PROTECTED_PLANET_TOKEN` is set, `protected_areas` endpoints serve live WDPA data; otherwise they serve the bundled INGT seed list and say so in the payload (`sources`, `source`, `note` fields). Regenerate the seed with `uv run scripts/refresh_protected_areas.py`.

**Local data** (`data-src/local/` → `app/data/local/`): Cabo Verde data that exists outside GBIF/iNaturalist/IUCN — a legal species list, national statistics, NGO monitoring reports. One directory per dataset, each with a `datasets.csv` stating provenance plus `taxa.csv` (checklists, legal lists) and/or `measurements.csv` (aggregates from reports: counts, rates, totals attached to a place, a period and a group, which is what reports actually publish). Those CSVs are the source of truth and are meant to be read in a PR. `uv run scripts/build_local_seed.py` validates them against `LocalDataset`/`ChecklistTaxon`/`Measurement` in `schemas.py`, resolves GBIF backbone keys (and, with `--inat`, iNaturalist ids) **at build time** so requests never depend on an upstream being up, and writes `app/data/local/*.json`. It fails the build on an unknown `measurement_type` (vocabulary in `data-src/local/measurement_types.txt`), `island_id`, `location_id` or `dataset_id`; an unresolvable name is not fatal, it is written with `gbif_match_type: NONE` and listed by `--report`. Three PDF sources have their own extractors (`scripts/extract_decreto_8_2022.py`, `scripts/extract_ine_2016.py`, `scripts/extract_romeiras_2015.py`), all needing `--with pdfplumber`. Each checks itself against a figure its own source states — INE's printed table totals, the shares in the Romeiras abstract — and refuses to write the CSV when they disagree. Those extractors **rewrite their CSV on every run**, so hand fixes go in that dataset's `corrections.csv` (keyed by `source_page` + `scientific_name`, with a `note` per row); the extractor applies them last and reports any that no longer match.

Served by `/v1/measurements` (filters: island, species, type, year, dataset; `include_totals` defaults to false so the source's own totals don't double-count), `/v1/measurements/types`, `/v1/measurements/{id}`, `/v1/checklist` (island, endemic, status, dataset, kingdom, q) and `/v1/checklist/statuses`. All are local reads with no fan-out, so they take the `120/minute` default. `SpeciesDetail.national_protection` is a **list**, filled from the checklist by `gbif_usage_key` — a bundled lookup, never an upstream call — and stays separate from `conservation` (GBIF's global IUCN category). A taxon is often named by several sources (65 of them are): *Caretta caretta* is in both Decreto-Lei 8/2022 and the 2018 sea turtle law, and endemic plants are in both the decree and the Romeiras assessment. Four taxa have sources that disagree outright, so every listing is served with its own category and source and none is merged or preferred. Routers copy rows with `model_copy` before attaching `_links`, because the loaders are `lru_cache`d and the rows are shared across requests. Rules that matter when editing: **never ingest a figure from a source whose link is broken** — if a reader cannot reach the document, the figure is not evidence, so leave it out and say why rather than transcribing it from a secondary summary (`uv run scripts/build_local_seed.py --check-links` re-checks every recorded url and fails on a dead one); verbatim names are never overwritten, resolved values sit beside them; national threat codes (`R`, `I`, `LR`, `PA`) have no modern IUCN equivalent and are stored as printed, separate from GBIF's global IUCN category; rows marked `is_total` are the source's own totals and must not be summed with their parts.

**HATEOAS:** Species and occurrence responses carry a HAL-style `_links` object built in `app/links.py`. Reference collections (islands, sources, beaches) are leaves and stay plain. When adding fields to `Species`/`Occurrence`, keep the link builders in sync.

**Rate limiting** (`app/rate_limiter.py`): slowapi with a global default (`120/minute`) plus tighter per-route limits (`20/minute` on the expensive species/occurrence routes). Storage is Redis when enabled, in-memory fallback otherwise. **The key is `client_ip`, not `get_remote_address`**: `X-Forwarded-For` is forgeable by anyone who can reach the service, so it is read only when the connection came from a peer in `CVBIO_TRUSTED_PROXIES` (empty by default = trust nobody and count against the socket address), and then only its **last** entry, the one the proxy appended. Set `CVBIO_TRUSTED_PROXIES="*"` on Railway, where the container is reachable only through Railway's edge. The Dockerfile deliberately **does not** pass `--proxy-headers`: that rewrites the peer address from the *first*, client-controlled entry, which would leave the limiter unable to tell a real address from a claimed one. Verified both ways in a container — untrusted peers cannot reset their limit with a header, and behind a trusted proxy two real clients still get separate buckets. Routes needing a limit take a `request: Request` param; `/health` and `/` are `@limiter.exempt`. `limiter.reset()` is called between tests.

**Config** (`app/config.py`): pydantic-settings, env prefix `CVBIO_`, reads `.env`. A single `settings` singleton is imported everywhere. `cors_origins` accepts either a JSON list or a plain comma-separated string.

## Project Boundaries

### In scope

- **Aggregating and attributing upstream data** for Cape Verde — GBIF/iNaturalist/Wikipedia/WDPA are merged and served with provenance intact. Keep `/v1/sources` and per-payload `source`/`license` fields accurate when adding a source; never claim or relicense.
- **Read-only `GET` endpoints** over that data (CORS `allow_methods=["GET"]`).
- **Best-effort enrichment.** A failing Wikipedia/IUCN/iNaturalist call must degrade to a partial response (via `clients.optional`), never a hard failure. Only the primary GBIF lookup for a route is allowed to 404/502.
- **Bundled seed data as a fallback** so protected-areas/beaches work without live tokens (`app/data/*.json`). Prefer live sources where one exists; regenerate seeds with the scripts rather than hand-editing.

### Out of scope

- **Persistence or user state.** The service is stateless by design — Redis and the in-process `TTLCache` are caches only, never a source of truth. No database, sessions, auth, or writes; if a cache is cold or absent, every endpoint must still work by fetching live or reading bundled seed data.
- **Mutating endpoints.** No `POST`/`PUT`/`DELETE`.
- **Anything beyond Cape Verde.** Scope is fixed to `country_code="CV"` / the iNaturalist place id in `config.py`. It is not a general-purpose biodiversity API.
- **Background work.** No workers, schedulers, or cross-request shared mutable state beyond the caches. Single process per replica; scale horizontally by replica.

## Conventions

- All source/client code is `async`; use `await clients.get_json(...)`, not `httpx` directly.
- New upstream integration = a new module in `app/sources/` whose fetch functions are wrapped in `@cached_redis` and pass a `source=` label to `get_json` (used in error messages).
- Response shapes are pydantic models in `app/schemas.py`; `Page[T]` is the generic paginated envelope.
- Deployment is Docker (`Dockerfile`) on Railway (`railway.toml`), one process per replica.
- `db/example_seed.py` builds a SQLite copy of the bundled data (`islands`, `sources`, `sites`, `local_datasets`, `local_taxa`, `local_measurements`). It is a derived artifact the API never reads: every row comes from `app/data/`, so the build is deterministic and offline, and it writes to a temp path then moves it into place only after verifying. The Dockerfile builds it at image-build time, before the image drops to the `app` user — read-only at runtime, so Railway's ephemeral filesystem and multiple replicas are both non-issues and no volume is needed. Path comes from `--db`, else `CVBIO_SQLITE_PATH`, else `db/cvbio.sqlite3`. **If it ever becomes writable**, it needs a Railway volume at `/data`, `CVBIO_SQLITE_PATH=/data/cvbio.sqlite3`, `RAILWAY_RUN_UID=0` (volumes mount as root while this image runs as uid 10001), one replica, and the build moved into the start command so a failed seed fails the deploy. The in-process cache is per-replica, so scaling out means each replica warms its own cache — scale with replicas, not workers.
