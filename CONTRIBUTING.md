# Contributing / Contribuir

Data and code contributions are welcome. Open an issue first if you are unsure
where your data fits.

## Sharing data / Partilhar dados

Local data lives in `data-src/local/`, one directory per dataset. Each
dataset has a `datasets.csv` with its provenance. Add taxa to `taxa.csv`,
report figures to `measurements.csv`, or both. The CSVs are the source of
truth and are reviewed in the pull request. Do not edit the JSON in
`app/data/local/` by hand; the build script writes it.

### Publication rules / Regras de publicação

- **Public data only.** `data-src/local/` is a public git directory. A dataset
  with `access=on_request` or `access=agreement` is rejected by the build.
  Restricted raw data must stay out of the repository and out of the git
  history. If a publisher approves an aggregated view, add only that view as a
  new dataset with `access=public`, its own citation and a note on what was
  left out.
- **Geographic precision.** Local data may name an island or a site label, not
  a GPS position. Do not add latitude, longitude or coordinate columns; the
  build rejects columns that are not approved fields. Never publish a precise
  location for a threatened species or a nesting site. Leave the field empty.
- **Sensitive species.** A species with a sensitive national status (`CR`,
  `EN`, `VU` or `R`) may not have a beach-level `location_id`; the build
  rejects it. Use an island or a protected area instead. Do not copy an
  obscured or generalised location as if it were exact. Keep the geography at
  the island level when the source gives only a count or a general area.
- **Minimum aggregation.** `measurements.csv` carries aggregates from reports
  and statistics, not individual records. Every row needs a period and a value
  or range; the build rejects a row without them. Do not add row-level
  occurrence data to a local dataset.
- **Publication delay.** Respect any embargo or delay the source sets. Do not
  publish figures before the agreed date, and record the limit in `notes` or
  `temporal_coverage`.
- **Attribution.** Every public dataset needs a publisher, a licence and a
  citation; the build rejects a dataset without a citation. Record the source
  URL and `retrieved_at`, and keep names and categories as the source prints
  them. Never claim or relicense someone else's data.
- **Withdrawal.** If a source withdraws or corrects data, open a pull request
  to remove or flag the affected rows and update `notes` and `retrieved_at`.
  Keep hand fixes in `corrections.csv` when a script rewrites the source CSV.
  A withdrawn dataset does not go into the next seed.
- **Approved fields.** Use only the columns defined in `app/schemas.py` for
  `LocalDataset`, `ChecklistTaxon` and `Measurement`. The build fails on an
  extra column, so a location, contact or other unapproved field cannot slip
  into the seed.
- **Dataset version and changelog.** Every dataset has a `version` column in
  `datasets.csv` (`x.y.z`, start at `1.0.0`) and a `CHANGELOG.md` in the same
  directory. The first `## <version>` heading in `CHANGELOG.md` must equal
  the `version` column; the build rejects a missing changelog or a version
  that does not match. When you add, fix or withdraw rows, bump the version
  and add a changelog entry in the same pull request. Use the form
  `## 1.0.1 — 2026-12-25` and one short bullet per change. The API serves
  both fields at `GET /v1/sources/{dataset_id}`.

## What format to use / Que formato usar

Use UTF-8 CSV with a header row.

- **`datasets.csv`**: `dataset_id`, `title`, `publisher`, `url`, `type`,
  `license`, `access`, `citation`, `temporal_coverage`, `retrieved_at`,
  `contact`, `notes`, `version`. Keep names, spellings and categories as the
  source prints them. Do not merge two source categories into one.
- **`CHANGELOG.md`**: one per dataset directory, next to `datasets.csv`.
  Start with `# Changelog`, then newest entry first. Each entry starts with
  `## <version> — <date>`, followed by short bullets that say what changed.
- **`taxa.csv`**: one row per listed taxon. Set `dataset_id`,
  `verbatim_name`, `scientific_name`, `rank`, `kingdom`, `family`,
  `national_status`, `national_status_label`, `source_page` and the other
  columns the dataset needs. Set `islands` only where the source states the
  island. Leave it empty when the source gives only a count.
- **`measurements.csv`**: one row per figure. Use an existing
  `measurement_type` from `data-src/local/measurement_types.txt`; the build
  fails on a new one, so add the type there in the same pull request. Use
  `is_total=yes` for a group total the source prints beside its parts. Never
  sum a report's own totals with its parts. Set `spatial_scope` to one of
  `national`, `island_wide`, `protected_area`, `monitored_beaches`, `site` or
  `marine`, set `coverage` to the area the source describes, and set
  `series_id` to group only comparable figures. Leave `survey_method` blank
  unless the source states it. The build rejects a `series_id` that mixes
  scopes, methods, species, types or units.
- **`corrections.csv`**: hand fixes for a file that a script rewrites. Key
  each row by `source_page` and `scientific_name`, with a `note`.

Then build and check:

```bash
uv run scripts/build_local_seed.py --offline   # rebuild from committed inputs
uv run scripts/build_local_seed.py --report report.md  # write the build report (counts, duplicates, unmatched names)
uv run scripts/build_local_seed.py --check-links
```

A new species name needs one online run to add its row to
`data-src/local/gbif_matches.csv`. Commit that file with your change. The
build refuses to write if a name has no row there.

Beaches and protected areas have their own inputs and scripts:
`data-src/beaches/beaches.json` with `uv run scripts/refresh_beaches.py`, and
`uv run scripts/refresh_protected_areas.py`. Edit the source, not the output.

## How sensitive locations are protected / Como são protegidos os locais sensíveis

Do not publish precise locations for threatened species or for nesting sites.

- For local data, give the island or a named site. Do not add GPS coordinates
  for a nest, a rare plant or another sensitive location, even if you have
  them. Leave the field empty.
- Do not copy an obscured or generalised location as if it were exact.
- Live records from GBIF and iNaturalist keep the coordinates those sources
  publish. Those sources apply their own rules for sensitive taxa; the API
  does not change them and does not reveal more.
- Beaches keep the coordinate precision of their source. A beach with no
  locatable source is served with `coordinates: null`.

If a pull request adds an exact location that looks sensitive, expect a
question before it is merged.

## Fixing or disputing a figure / Corrigir ou contestar um dado

Every figure keeps its dataset, source section and page. If one is wrong:

1. Open an issue with the row, the source page and what the source actually
   says. A link to the page or a screenshot helps.
2. If the source disagrees with us, send a pull request that fixes the CSV.
   For a file a script rewrites, put the fix in that dataset's
   `corrections.csv`, not in the generated CSV.
3. If the source itself is wrong or two sources disagree, say so. Conflicting
   values are kept side by side on purpose, each with its own `dataset_id`.
   We do not pick a winner.

## Contributing code / Contribuir com código

```bash
uv sync                                # install dependencies
uv run pytest                          # run all tests
uv run pytest tests/test_routes.py     # one file
uv run pytest -k checklist             # tests that match a name
uv run ruff check .                    # lint
uv run main.py                         # dev server with reload
```

- Add a test for a new route or a fixed bug. Tests must not call the network;
  stub the upstream adapters, as the existing tests do.
- Run `uv run pytest`, `uv run ruff check .` and `uv run mypy` before you
  push. CI runs all three, rebuilds the local seed offline and checks the
  SQLite seed builds cleanly.
- Keep local data changes in `data-src/`, then rebuild the seed with
  `uv run scripts/build_local_seed.py --offline` and commit the output with
  it, together with the dataset's `version` bump and `CHANGELOG.md` entry.
- Routes are read-only `GET` endpoints. Do not add writes, sessions or user
  state.
- Follow the contract in [docs/API_VERSIONING.md](docs/API_VERSIONING.md).
  Additions stay in `/v1`; a breaking change needs `/v2` and a new release.
  New routes and edits must not change the meaning of existing fields,
  defaults or error shapes. A deprecated route answers with `Deprecation`,
  `Sunset` and `Link` headers for at least 6 months.
- `/health` reports cache and monitoring counters (`monitoring.py`). If you
  add an upstream call, pass its source name to `clients.get_json` so failures
  are counted per source.

## Repository layout

- `app/` — routers, schemas, clients, cache, monitoring and bundled data.
- `static/` — homepage (`/`) and dashboard (`/dashboard`).
- `data-src/` — source inputs, including `data-src/local/<dataset>/`.
- `app/data/` — generated seed files; rebuild, do not edit.
- `scripts/` — seed builder and source extractors.
- `db/` — SQLite seed builder; the database is a derived artifact.
- `docs/` — screenshots and `API_VERSIONING.md`.
- `tests/` — pytest suite; upstreams are stubbed.
- `RATIONALE.md` — why the API is shaped as it is.

## Contact / Contacto

Open an issue on GitHub:
<https://github.com/thypirate/biodiv-cv/issues>.
