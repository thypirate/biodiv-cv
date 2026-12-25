## Explore Cabo Verde’s biodiversity

Search a species and see which local source lists it, its published status and the page it came from — for example *Asparagus squarrosus*: [open the homepage](https://nosbiodiv.cv/).

![Homepage search for Asparagus squarrosus](docs/homepage-search.png)

| Source | Published status | Page |
| --- | --- | --- |
| Decreto-Lei 8/2022 | Risco Baixo (LR) | 18 |
| IUCN Red List assessment of the Cape Verde endemic flora (Romeiras et al. 2015) | NT | 5 |

A dashboard at `/dashboard` maps occurrence records from `/v1/occurrences/geojson`
and shows country statistics from `/v1/occurrences/stats`.

## Cabo Verde Biodiversidade Data API

An open API aggregating biodiversity observations, species
information, conservation status and protected areas for **Cape Verde**.

Live at **<https://nosbiodiv.cv>** — [interactive docs](https://nosbiodiv.cv/docs),
[OpenAPI spec](https://nosbiodiv.cv/openapi.json).

Cabo Verde's biodiversity data is scattered: some in global databases that know
little about the islands, much of it in national statistics, legal annexes and
NGO monitoring reports that exist only as PDFs. This brings both together behind
one API, with every figure traceable to the document it came from — so anyone
building for Cabo Verde can query it instead of re-typing it, and can check who
said what. Contributions of local data are welcome; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Quick start

You need [uv](https://docs.astral.sh/uv/) to install the dependencies and a
Redis server. The SQLite database is built from the bundled data, so no
database server is needed.

1. Install dependencies and build the local SQLite database:

   ```bash
   uv sync
   uv run python -m db.example_seed     # writes db/cvbio.sqlite3
   ```

2. Start Redis in a second terminal:

   ```bash
   docker run --rm -p 6379:6379 redis:7
   ```

   Outside test mode the API needs Redis at startup, or it exits with an
error. To look at the page without Redis, start the API with
`CVBIO_TESTING=true`: that turns off the cache and keeps rate limits in
memory.

3. Start the API:

   ```bash
   uv run main.py     # http://127.0.0.1:8000
   ```

- Homepage search: <http://127.0.0.1:8000/>
- Dashboard (map and country stats): <http://127.0.0.1:8000/dashboard>
- Interactive docs: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>
- Health, cache and monitoring stats: <http://127.0.0.1:8000/health>

The local routes (checklist, measurements, islands, beaches, protected areas)
work offline from the SQLite database. The species and occurrence routes call
GBIF, iNaturalist and Wikipedia, so they need internet access.

### Run with Docker Compose

`compose.yaml` starts the API and Redis together. The image builds the SQLite
database itself, so no local database or Redis is needed:

```bash
docker compose up --build          # http://127.0.0.1:8000
```

### Configuration

Copy `.env.example` to `.env` to change settings. Every variable is prefixed
`CVBIO_` except `PORT`.

| Variable | Default | What it does |
| --- | --- | --- |
| `CVBIO_REDIS_HOST` | `localhost` | Redis host |
| `CVBIO_REDIS_PORT` | `6379` | Redis port |
| `CVBIO_REDIS_DB` | `0` | Redis database number |
| `CVBIO_REDIS_USERNAME` | unset | Redis user, when the server needs one |
| `CVBIO_REDIS_PWD` | unset | Redis password, when the server needs one |
| `CVBIO_SQLITE_PATH` | `db/cvbio.sqlite3` | Path to the SQLite database |
| `CVBIO_TESTING` | `false` | Turns off Redis and the cache for local work and tests |
| `CVBIO_TRUSTED_PROXIES` | empty | Peers allowed to set `X-Forwarded-For`. Set to `*` on Railway |
| `CVBIO_CORS_ORIGINS` | `*` | Allowed browser origins, comma-separated or a JSON list |
| `CVBIO_PROTECTED_PLANET_TOKEN` | unset | Free WDPA key for live protected-area data |
| `PORT` | `8000` | Listen port, set by the host in production |

## Endpoints

| Endpoint                               | What it does                                                                                              |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `GET /health`                          | Liveness, release and contract version, cache stats, request error rate and upstream failure counts       |
| `GET /v1/species/search?q=`            | Search the GBIF backbone by scientific or common name                                                     |
| `GET /v1/species/resolve?name=`        | Fuzzy-match a scientific name to a full profile                                                           |
| `GET /v1/species/top?limit=`           | Most-recorded species as `{"results": [...], "unavailable": [keys]}`; `fields=light` skips enrichment      |
| `GET /v1/species/{key}`                | Merged profile: taxonomy, common names, IUCN status, Wikipedia summary, record count, national protection |
| `GET /v1/species/{key}/conservation`   | IUCN Red List category alone                                                                              |
| `GET /v1/occurrences`                  | Records in Cape Verde — filter by taxon, name, year, island, basis of record, coordinates                |
| `GET /v1/occurrences/geojson`          | Occurrence records as a GeoJSON FeatureCollection                                                         |
| `GET /v1/occurrences/clusters`         | Occurrence records grouped into GeoJSON map markers with counts                                           |
| `GET /v1/occurrences/stats`            | National totals, breakdown by kingdom, basis of record and year                                           |
| `GET /v1/observations`                 | Community observations from iNaturalist                                                                   |
| `GET /v1/protected-areas`              | All 47 protected areas, filterable by island and legal category                                           |
| `GET /v1/protected-areas/designations` | The five legal categories, with counts and total area                                                     |
| `GET /v1/protected-areas/geojson`      | Protected areas as GeoJSON; uses source polygons when available, else bounding boxes                      |
| `GET /v1/protected-areas/{id}`         | One protected area, with area, centroid, bbox and establishing decree                                     |
| `GET /v1/protected-areas/{id}/species` | Species named in bundled local measurements linked to the area by `location_id`                           |
| `GET /v1/islands`                      | The ten islands, with area and highest point                                                              |
| `GET /v1/islands/{id}`                 | One island                                                                                                |
| `GET /v1/islands/{id}/species`         | Species on one island: bundled local records plus up to `limit` top GBIF species; `gbif_capped` says if more may exist |
| `GET /v1/islands/{id}/stats`           | Island indicators: GBIF records, local species and measurements, protected areas and beaches              |
| `GET /v1/sources`                      | Every source — upstream APIs and ten local datasets — with licence, publisher, citation and notes        |
| `GET /v1/sources/{key}`                | Full provenance record for one source; 404 for an unknown key                                             |
| `GET /v1/sources/{key}/citation`       | Citation for one source                                                                                   |
| `GET /v1/sources/{key}/coverage`       | Time range covered by one source                                                                          |
| `GET /v1/beaches`                      | Lists known beaches in Cape Verde — filter by island id or name                                           |
| `GET /v1/beaches/{id}`                 | One beach in Cape Verde                                                                                   |
| `GET /v1/checklist`                    | Taxa on Cape Verde's own lists — filter by island, endemism, national category, kingdom, text             |
| `GET /v1/checklist/statuses`           | National threat categories, with counts and the labels each source prints                                 |
| `GET /v1/endemic-species`              | Endemic taxa — filter by island, kingdom, endemism type, establishment means, status and text             |
| `GET /v1/endemic-species/stats`        | Counts of endemic taxa by endemism type, kingdom, establishment means, national status and island         |
| `GET /v1/marine/occurrences`           | Marine records from OBIS in OBIS area 36 (Cape Verde); paged by `after` cursor, kept apart from GBIF      |
| `GET /v1/marine/species/{name}`        | WoRMS name check with AphiaID and accepted name, plus the OBIS record count for that area                 |
| `GET /v1/measurements`                 | Figures from national statistics and monitoring reports — filter by island, species, type, year           |
| `GET /v1/measurements/types`           | The measurement vocabulary in use, with counts, units and datasets                                        |
| `GET /v1/measurements/{id}`            | One measurement, with its provenance                                                                      |
| `GET /v1/analytics/timeseries`         | Comparable measurement series over time — filter by island, species, type, `from`, `to`                    |
| `GET /v1/analytics/species-richness`   | Species and endemic species totals by island                                                              |
| `GET /v1/analytics/endemism`           | Endemic species share by island, plus national figures kept apart by dataset                              |
| `GET /v1/analytics/conservation`       | National threat categories as printed, with conservation indicators                                       |
| `GET /v1/analytics/seasonality`        | Months covered by each reported monitoring season                                                         |

Species and occurrence responses carry hypermedia `_links` — see
[Hypermedia (HATEOAS)](#hypermedia-hateoas).

### Local data

The last five endpoints serve data that exists **outside** GBIF, iNaturalist and
the IUCN Red List: Cabo Verde's legally protected species list, national
statistics, a peer-reviewed assessment of the endemic flora, and sea-turtle
monitoring by the NGOs that do the counting. Ten datasets, each registered in
`/v1/sources` with its licence, citation and a note on how it was read.

Two habits of this data are worth knowing before you query it.

**Nothing is merged.** Where sources disagree, every statement is served. A
species profile therefore carries `conservation` (GBIF's global IUCN category)
_and_ a `national_protection` array, which may hold several entries:

```bash
curl 'http://127.0.0.1:8000/v1/species/2768857'   # Asparagus squarrosus
```

```json
{
  "canonical_name": "Asparagus squarrosus",
  "conservation": { "code": "LC", "source": "GBIF / IUCN Red List" },
  "national_protection": [
    {
      "status": "LR",
      "status_label": "Risco Baixo (LR)",
      "legal_protection": "Decreto-Lei 8/2022, Anexo I",
      "dataset_id": "decreto-lei-8-2022"
    },
    {
      "status": "NT",
      "status_label": "NT",
      "status_criteria": null,
      "dataset_id": "romeiras-2015"
    }
  ]
}
```

Three different answers — `LC`, `LR`, `NT` — none derived from the others. `LR`
is not even a current IUCN code: it is the pre-2001 category the 2022 decree
still carries, which the 2015 assessment revised to `NT`. Picking one is the
client's call, and `dataset_id` says who said what. `national_protection` is an
array that is usually empty, never `null`.

**Totals are flagged, not hidden.** National statistics print group totals
beside their parts, so `/v1/measurements` leaves rows marked `is_total` out
unless you pass `include_totals=true`. Summing a page without that in mind
double-counts.

```bash
curl 'http://127.0.0.1:8000/v1/measurements?island=boa-vista&species=Caretta%20caretta&type=nest_count'
```

Every local dataset is versioned. Its `datasets.csv` states a `version`
(`1.0.0`) and its directory holds a `CHANGELOG.md` whose newest `## <version>`
entry matches it. `GET /v1/sources/{key}` serves `version` and `changelog` for
each local dataset, so a client can tell which release of a dataset it read.

Rebuild the bundled data from the reviewable CSVs in `data-src/local/` with
`uv run scripts/build_local_seed.py` (add `--check-links` to re-verify every
source URL still resolves). The build accepts public datasets only and rejects
non-public `access`, unapproved columns, missing or unmatched dataset versions
and changelogs, and rows without a citation. See
[CONTRIBUTING.md](CONTRIBUTING.md#publication-rules--regras-de-publicação) for
the publication rules.

The beach list is generated too: `data-src/beaches/beaches.json` is the
compiled, source-referenced inventory, and `uv run scripts/refresh_beaches.py`
projects it into the served `app/data/beaches.json`. Edit the source, not the
output. Each beach's id is pinned in that source rather than derived from its
name, so an id survives a rename or a rebuild from scratch; `--assign-ids`
mints one for a newly added beach.

```bash
curl 'http://127.0.0.1:8000/v1/species/resolve?name=Calonectris%20edwardsii'
```

```json
{
  "gbif_key": 2481518,
  "scientific_name": "Calonectris edwardsii (Oustalet, 1883)",
  "vernacular_names": ["cagarra-de-cabo-verde", "Cape Verde Shearwater"],
  "taxonomy": { "class": "Aves", "family": "Procellariidae" },
  "conservation": { "category": "NEAR_THREATENED", "code": "NT" },
  "summary": {
    "extract": "The Cape Verde shearwater, or cagarra locally, is …"
  },
  "occurrence_count_cv": 1078
}
```

## Hypermedia (HATEOAS)

Species and occurrence responses carry a HAL-style `_links` object so a client
can navigate the API without hardcoding URL templates. Reference collections
(islands, sources, protected areas, stats) are leaves with nothing to link to,
so they stay plain.

```json
"_links": {
  "self":         { "href": "/v1/species/2481518", "title": "Full species profile" },
  "conservation": { "href": "/v1/species/2481518/conservation", "title": "IUCN Red List status" },
  "occurrences":  { "href": "/v1/occurrences?taxon_key=2481518", "title": "Records of this taxon in Cape Verde" },
  "observations": { "href": "/v1/observations?scientific_name=Calonectris+edwardsii", "title": "Community observations" },
  "gbif":         { "href": "https://www.gbif.org/species/2481518", "title": "GBIF species page" }
}
```

An occurrence links back at its taxon and out at the original record:

```json
"_links": {
  "species":             { "href": "/v1/species/2481518" },
  "species_occurrences": { "href": "/v1/occurrences?taxon_key=2481518" },
  "source_record":       { "href": "https://www.gbif.org/occurrence/5938415534" }
}
```

## SQLite runtime data

Local/reference API routes read from a read-only SQLite database. Its source
files remain reviewable in `data-src/` and `app/data/`; rebuild the database
after changing those inputs:

```bash
uv run python -m db.example_seed          # writes db/cvbio.sqlite3
uv run python -m db.example_seed --check  # verify a clean build, write nothing
```

The file is derived from the bundled data, so its build is deterministic and
offline. It contains islands, sources, sites, beach provenance, local datasets,
checklist taxa, and measurements. The API opens it read-only at startup and
fails startup if it is missing or has an unsupported schema version. Redis is
required in production and is the only cache for upstream responses.

The Docker image builds the database before startup, so Railway's ephemeral
filesystem and multiple replicas are not a problem: each image has the same
immutable database, and no volume is needed. Publishing updated local data
means rebuilding and deploying the image.

```sql
-- where two sources disagree about the same taxon
SELECT a.scientific_name, a.dataset_id, a.national_status,
       b.dataset_id, b.national_status
FROM local_taxa a
JOIN local_taxa b ON a.gbif_usage_key = b.gbif_usage_key
                 AND a.dataset_id < b.dataset_id
WHERE a.national_status <> b.national_status;
```

## API versioning and deprecation

The data contract is `v1`: routes live under `/v1` and every response carries
`X-API-Version: v1`. The release version (`1.0.0`) is the OpenAPI
`info.version` and appears in `/health`. Compatible additions stay in `v1`;
breaking changes go to `/v2`. A deprecated part of `v1` is announced with
`Deprecation`, `Sunset` and `Link` headers and kept for at least 6 months
before removal. The full policy is in
[docs/API_VERSIONING.md](docs/API_VERSIONING.md).

## Monitoring

`GET /health` reports counters since the process started. `cache` shows hits,
fresh fetches, coalesced calls, writes, stale fallbacks and upstream errors.
`monitoring` shows counted requests (`requests_total`, `by_status`,
`rate_limited`), `error_rate` (the share of counted requests answered with
5xx) and `upstream_failures` per source for calls that ended in a 502 or 504.
Health probes are not counted.

## Repository layout

- `app/` — API code: routers, schemas, clients, cache, monitoring and data.
- `static/` — homepage and dashboard pages, served by the API.
- `data-src/` — reviewable data inputs; local datasets under `data-src/local/`.
- `app/data/` — bundled data built from `data-src/`; do not edit by hand.
- `scripts/` — seed builders and extractors for the bundled data.
- `db/` — SQLite example seed builder; the database is a derived artifact.
- `docs/` — screenshots and the API versioning policy.
- `tests/` — pytest suite; upstreams are stubbed, so tests need no network.

## Tests

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

## Licence

**The code** is MIT.

**The data is not ours to license.** Every record stays under the terms of
whoever produced it, and those terms differ: GBIF and iNaturalist records are
per-dataset and per-observation (CC0, CC BY or CC BY-NC), Wikipedia summaries
are CC BY-SA 4.0, the INGT protected-area layer is CC BY 4.0, WDPA is
non-commercial, and the national statistics and NGO reports are cited with
attribution required unless their publisher says otherwise.

`GET /v1/sources` lists every source behind a response with its licence,
citation and a note on how it was read; paginated responses name the datasets
they drew on in `sources`, and `retrieved_at` says when that data was obtained.
Before reusing anything, check the terms of the specific sources involved and
cite them — especially for anything commercial, where the non-commercial and
share-alike terms above bite.
