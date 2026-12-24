## Explore Cabo Verde’s biodiversity

Search a species and see which local source lists it, its published status and the page it came from — for example *Asparagus squarrosus*: [open the homepage](https://nosbiodiv.cv/).

![Homepage search for Asparagus squarrosus](docs/homepage-search.png)

| Source | Published status | Page |
| --- | --- | --- |
| Decreto-Lei 8/2022 | Risco Baixo (LR) | 18 |
| IUCN Red List assessment of the Cape Verde endemic flora (Romeiras et al. 2015) | NT | 5 |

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

```bash
uv sync
uv run main.py           # http://127.0.0.1:8000
```

- Interactive docs: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

## Endpoints

| Endpoint                               | What it does                                                                                              |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `GET /health`                          | Liveness, plus cache hit rate and what the cache has done since boot                                      |
| `GET /v1/species/search?q=`            | Search the GBIF backbone by scientific or common name                                                     |
| `GET /v1/species/resolve?name=`        | Fuzzy-match a scientific name to a full profile                                                           |
| `GET /v1/species/top?limit=`           | Most-recorded species in Cape Verde                                                                       |
| `GET /v1/species/{key}`                | Merged profile: taxonomy, common names, IUCN status, Wikipedia summary, record count, national protection |
| `GET /v1/species/{key}/conservation`   | IUCN Red List category alone                                                                              |
| `GET /v1/occurrences`                  | Records in Cape Verde — filter by taxon, name, year, basis of record, coordinates                         |
| `GET /v1/occurrences/stats`            | National totals, breakdown by kingdom, basis of record and year                                           |
| `GET /v1/observations`                 | Community observations from iNaturalist                                                                   |
| `GET /v1/protected-areas`              | All 47 protected areas, filterable by island and legal category                                           |
| `GET /v1/protected-areas/designations` | The five legal categories, with counts and total area                                                     |
| `GET /v1/protected-areas/{id}`         | One protected area, with area, centroid, bbox and establishing decree                                     |
| `GET /v1/islands`                      | The ten islands, with area and highest point                                                              |
| `GET /v1/islands/{id}`                 | One island                                                                                                |
| `GET /v1/sources`                      | Every source — upstream APIs and the ten local datasets — with licence and provenance                     |
| `GET /v1/beaches`                      | Lists known beaches in Cape Verde                                                                         |
| `GET /v1/beaches/{id}`                 | One beach in Cape Verde                                                                                   |
| `GET /v1/checklist`                    | Taxa on Cape Verde's own lists — filter by island, endemism, national category, kingdom, text             |
| `GET /v1/checklist/statuses`           | National threat categories, with counts and the labels each source prints                                 |
| `GET /v1/measurements`                 | Figures from national statistics and monitoring reports — filter by island, species, type, year           |
| `GET /v1/measurements/types`           | The measurement vocabulary in use, with counts, units and datasets                                        |
| `GET /v1/measurements/{id}`            | One measurement, with its provenance                                                                      |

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

Rebuild the bundled data from the reviewable CSVs in `data-src/local/` with
`uv run scripts/build_local_seed.py` (add `--check-links` to re-verify every
source URL still resolves).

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

## Tests

```bash
uv run pytest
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
