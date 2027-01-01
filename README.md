## Explore Cabo Verde’s biodiversity

Search for a species to see its distribution, national legal status, and
conservation sources. For example, search for *Asparagus squarrosus* on the
[homepage](https://nosbiodiv.cv/).

![Homepage search for Asparagus squarrosus, with a species card and two local records](docs/homepage-search.png)

*Plant photo: [Duarte Frade](https://commons.wikimedia.org/wiki/File:Asparagus_squarrosus_4440515.jpg),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Text in the card:
[Wikipedia](https://en.wikipedia.org/wiki/Asparagus_squarrosus), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).*

| Source | Published status | Page |
| --- | --- | --- |
| Decreto-Lei 8/2022 | Risco Baixo (LR) | 18 |
| IUCN Red List assessment of the Cape Verde endemic flora (Romeiras et al. 2015) | NT | 5 |

The [dashboard](/dashboard) shows a map of species records and summary totals
for Cabo Verde's biodiversity.

Search for a species on the homepage to see its photo, names, conservation status
and a short description. Search on the dashboard to map its records, list them and
see their photos. Use the scientific name; some Portuguese names also work.

## Cabo Verde Biodiversidade Data API

This is an open website and API for biodiversity information about **Cabo
Verde**. It brings species observations, conservation status, and protected
areas together from several public sources.

Visit the live service at **<https://nosbiodiv.cv>**:

- [Homepage](https://nosbiodiv.cv/)
- [Interactive API documentation](https://nosbiodiv.cv/docs)
- [OpenAPI description](https://nosbiodiv.cv/openapi.json)

Biodiversity information is spread across many organisations and publications.
Some data comes from international databases, while other data comes from
national reports and legal documents. This project gathers those sources in
one place and clearly identifies where each piece of information came from.

Local data contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

### Example of use

[Atlas da Biosfera](https://atlas-cv-jade.vercel.app/) is a demo of what can be
built with this API. It is an interactive atlas in Portuguese and
[English](https://atlas-cv-jade.vercel.app/en) that uses the API for national
record totals and species profiles.

**Credits:** Atlas da Biosfera is designed and built by
[Atum Fresku](https://atumfresku.cv).
## Quick start

You will need [uv](https://docs.astral.sh/uv/) and a Redis server. Redis lets
the API reuse recent answers and keeps working better when an external website
is slow or temporarily unavailable.

1. Install the project and prepare its local data:

   ```bash
   uv sync
   uv run python -m db.example_seed
   ```

2. Start Redis in another terminal:

   ```bash
   docker run --rm -p 6379:6379 redis:7
   ```

3. Start the API:

   ```bash
   uv run main.py
   ```

The API is available at <http://127.0.0.1:8000>.

- Homepage: <http://127.0.0.1:8000/>
- Dashboard: <http://127.0.0.1:8000/dashboard>
- Interactive documentation: <http://127.0.0.1:8000/docs>
- API description: <http://127.0.0.1:8000/openapi.json>
- Health and service information: <http://127.0.0.1:8000/health>

For a simple local trial without Redis, set `CVBIO_TESTING=true` before
starting the API. This option is for local development and tests, not for a
public service.

### Run with Docker Compose

Docker Compose starts the API and Redis together:

```bash
docker compose up --build
```

The website is then available at <http://127.0.0.1:8000>.

### Configuration

Copy `.env.example` to `.env` to change settings. Variables whose names begin
with `CVBIO_` are read from the environment.

| Variable | Default | Purpose |
| --- | --- | --- |
| `CVBIO_REDIS_HOST` | `localhost` | Redis server address |
| `CVBIO_REDIS_PORT` | `6379` | Redis server port |
| `CVBIO_REDIS_DB` | `0` | Redis database number |
| `CVBIO_REDIS_USERNAME` | unset | Redis username, if required |
| `CVBIO_REDIS_PWD` | unset | Redis password, if required |
| `CVBIO_SQLITE_PATH` | `db/cvbio.sqlite3` | Local reference-data database |
| `CVBIO_TESTING` | `false` | Use local test settings without Redis |
| `CVBIO_TRUSTED_PROXIES` | empty | Trusted network addresses in front of the API |
| `CVBIO_CLIENT_IP_HEADER` | unset | Header with the visitor's real address, set by a trusted proxy |
| `CVBIO_CORS_ORIGINS` | `*` | Website addresses allowed to call the API |
| `PORT` | `8000` | Port used by the web server |

## Endpoints

| Endpoint | What it does |
| --- | --- |
| `GET /health` | Reports whether the service is running and how it is being used |
| `GET /v1/species/search?q=` | Searches for a species by common or scientific name |
| `GET /v1/species/resolve?name=` | Finds the closest matching species profile |
| `GET /v1/species/top?limit=` | Lists species with the most records |
| `GET /v1/species/{key}` | Shows the combined profile for one species |
| `GET /v1/species/{key}/conservation` | Shows the IUCN conservation status |
| `GET /v1/occurrences` | Lists biodiversity records in Cabo Verde |
| `GET /v1/occurrences/geojson` | Returns records in a format used by maps |
| `GET /v1/occurrences/clusters` | Groups nearby records for map display |
| `GET /v1/occurrences/stats` | Shows national record totals and summaries |
| `GET /v1/observations` | Lists observations submitted by the community |
| `GET /v1/protected-areas` | Lists protected areas and their names |
| `GET /v1/protected-areas/designations` | Summarises protected-area categories |
| `GET /v1/protected-areas/geojson` | Returns protected areas in a format used by maps |
| `GET /v1/protected-areas/{id}` | Shows one protected area |
| `GET /v1/protected-areas/{id}/species` | Lists species linked to a protected area |
| `GET /v1/islands` | Lists Cabo Verde's islands |
| `GET /v1/islands/{id}` | Shows one island |
| `GET /v1/islands/{id}/species` | Lists species recorded on an island |
| `GET /v1/islands/{id}/stats` | Shows island totals and indicators |
| `GET /v1/sources` | Lists data sources and their usage terms |
| `GET /v1/sources/{key}` | Shows details for one source |
| `GET /v1/sources/{key}/citation` | Returns the source citation |
| `GET /v1/sources/{key}/coverage` | Shows the time period covered by the source |
| `GET /v1/beaches` | Lists beaches, with optional island or name filters |
| `GET /v1/beaches/{id}` | Shows one beach |
| `GET /v1/checklist` | Lists species from Cabo Verde's own lists |
| `GET /v1/checklist/statuses` | Lists national conservation categories |
| `GET /v1/endemic-species` | Lists species found only in Cabo Verde or some of its islands |
| `GET /v1/endemic-species/stats` | Summarises endemic species by island and status |
| `GET /v1/marine/occurrences` | Lists marine records from the Cape Verde area |
| `GET /v1/marine/species/{name}` | Checks a marine species name |
| `GET /v1/measurements` | Lists figures from reports and national statistics |
| `GET /v1/measurements/types` | Lists available measurement categories |
| `GET /v1/measurements/{id}` | Shows one measurement and where it came from |
| `GET /v1/analytics/timeseries` | Shows measurements across comparable periods |
| `GET /v1/analytics/species-richness` | Compares species totals between islands |
| `GET /v1/analytics/endemism` | Shows how common endemic species are |
| `GET /v1/analytics/conservation` | Summarises published conservation categories |
| `GET /v1/analytics/seasonality` | Shows the months covered by reported surveys |

**2026-12-29 — Version 1.0.1:** GBIF totals are about 10% lower nationally.
They no longer count survey absences, which are entries saying a species was
looked for but not found. The change varies by species and filter.

Open <https://nosbiodiv.cv/docs> to try the endpoints and see parameters,
example responses, and downloadable API descriptions.

### Local data

The checklist, measurements, islands, beaches, and protected-area sections use
carefully maintained local datasets. These include legal lists, national
statistics, plant assessments, and sea-turtle monitoring reports.

**Different sources can give different answers.** The API keeps those answers
separate. For example, one species profile can include:

- a global IUCN category;
- a status printed in a national decree; and
- a status published in a scientific assessment.

```bash
curl 'http://127.0.0.1:8000/v1/species/2768857'
```

```json
{
  "canonical_name": "Asparagus squarrosus",
  "conservation": { "code": "LC", "source": "GBIF / IUCN Red List" },
  "national_protection": [
    {
      "status": "LR",
      "status_label": "Risco Baixo (LR)",
      "dataset_id": "decreto-lei-8-2022"
    },
    {
      "status": "NT",
      "status_label": "NT",
      "dataset_id": "romeiras-2015"
    }
  ]
}
```

The API does not choose which answer is correct. The `dataset_id` and source
page show who published each value.

**Report totals are kept separate from detailed figures.** A report may give
both an overall total and the groups that make up that total. Rows marked
`is_total` are excluded unless `include_totals=true` is provided. This helps
prevent the same number from being counted twice.

```bash
curl 'http://127.0.0.1:8000/v1/measurements?island=boa-vista&species=Caretta%20caretta&type=nest_count'
```

Each local dataset has a version and a changelog. The API includes this
information in source responses so users can identify the release used.

To rebuild local files from the reviewable CSV sources:

```bash
uv run scripts/build_local_seed.py --offline
```

More information is available in [CONTRIBUTING.md](CONTRIBUTING.md).

The beach list is also generated. Change
`data-src/beaches/beaches.json`, then run:

```bash
uv run scripts/refresh_beaches.py
```

## Hypermedia (HATEOAS)

Species and occurrence responses include links to related information. These
links let another application move through the API without needing to know
every URL format in advance.

```json
"_links": {
  "self": { "href": "/v1/species/2481518" },
  "conservation": { "href": "/v1/species/2481518/conservation" },
  "occurrences": { "href": "/v1/occurrences?taxon_key=2481518" },
  "observations": { "href": "/v1/observations?scientific_name=Calonectris+edwardsii" },
  "gbif": { "href": "https://www.gbif.org/species/2481518" }
}
```

An occurrence can also link to its species and to the original published
record:

```json
"_links": {
  "species": { "href": "/v1/species/2481518" },
  "species_occurrences": { "href": "/v1/occurrences?taxon_key=2481518" },
  "source_record": { "href": "https://www.gbif.org/occurrence/5938415534" }
}
```

Lists of islands, sources, beaches, and protected areas are simple collections
and do not include these navigation links.

## SQLite runtime data

The API uses a read-only local database for islands, beaches, protected areas,
checklists, measurements, and source information. Source files are kept in
`data-src/` and `app/data/`.

After changing those sources, rebuild the database:

```bash
uv run python -m db.example_seed
uv run python -m db.example_seed --check
```

The database is an output of the source files, not a separate place to edit
data. The API opens it in read-only mode and checks that it has a supported
structure.

For deployments, Docker builds the database when the application image is
created. Every deployment uses the same database, so no database volume is
needed.

## API versioning and deprecation

The current data contract is **v1**. Routes begin with `/v1`, and responses
identify the API version in `X-API-Version`.

Small additions that do not break existing applications may remain in v1.
Changes that would break existing applications require a new version, such as
`/v2`. When a route or field is deprecated, the API announces this in advance
and keeps it available for at least six months.

Read the complete policy in
[docs/API_VERSIONING.md](docs/API_VERSIONING.md).

## Monitoring

`GET /health` reports service activity, including cache use, request totals,
errors, and failed calls to external sources.

Hosting platforms use the same health check to confirm that the service is
running. These checks are not included in request totals.

The API can also send OpenTelemetry traces, which show where a request spent
its time: the cache, an external source, or retries. Tracing is off unless
`OTEL_EXPORTER_OTLP_ENDPOINT` is set.

## Repository layout

- `app/` — website and API code
- `static/` — homepage and dashboard pages
- `data-src/` — source data that can be reviewed and changed
- `app/data/` — bundled data generated from `data-src/`
- `scripts/` — tools that build and refresh local data
- `db/` — local database builder
- `docs/` — screenshots and API policy
- `tests/` — automated tests

## Tests

```bash
uv run pytest
uv run ruff check .
uv run mypy
```

## Licence

**The code** is available under the MIT Licence.

**The data belongs to the organisations and people that published it.** Every
source keeps its own usage terms. GBIF and iNaturalist observations may use
different licences. Wikipedia, protected-area data, national reports, and NGO
reports also have their own attribution requirements.

`GET /v1/sources` lists every data source and its licence. Always check the
original terms before reuse, especially for commercial projects.
