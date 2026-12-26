# Contributing

Data and code contributions are welcome. If you are unsure where your
information belongs, open an issue first.

## Sharing data

Local datasets live in `data-src/local/`. Each dataset has its own folder.

- `datasets.csv` describes the dataset and where it came from.
- `taxa.csv` contains named species or other taxa.
- `measurements.csv` contains published totals, counts, or ranges.
- `CHANGELOG.md` records changes to the dataset.

The CSV files are the source of truth. Do not edit the generated JSON files in
`app/data/local/` directly.

### Publication rules

- **Use public data only.** Do not add information that is restricted or shared
  only by agreement. If only a public summary is available, publish the summary
  as a separate dataset with its own citation.
- **Protect precise locations.** Do not publish map coordinates or exact
  nesting places for threatened or sensitive species. Use an island or a
  named protected area instead.
- **Use only report-level totals.** Add counts and aggregates from reports,
  not private or individual occurrence records.
- **Respect publication delays.** Wait until any embargo has ended before
  sharing new figures.
- **Give credit.** Record the publisher, licence, citation, source link,
  retrieval date, and any limits on the data. Do not relicense someone else's
  work.
- **Remove corrected or withdrawn data promptly.** Open a pull request to
  remove or mark affected rows and update the notes and retrieval date.
- **Use approved fields.** Only the columns defined in `app/schemas.py` can be
  used for datasets, taxa, and measurements.
- **Keep a version and changelog.** Every dataset needs a version such as
  `1.0.0` in `datasets.csv` and a matching `## 1.0.0 — YYYY-MM-DD` heading in
  `CHANGELOG.md`. Increase the version whenever data is added, corrected, or
  withdrawn.

## What format to use

Use UTF-8 CSV files with a header row.

- **`datasets.csv`** — add `dataset_id`, `title`, `publisher`, `url`, `type`,
  `license`, `access`, `citation`, `temporal_coverage`, `retrieved_at`,
  `contact`, `notes`, and `version`.
- **`CHANGELOG.md`** — begin with `# Changelog`, with the newest version
  first. Use `## <version> — <date>` and short bullets describing the change.
- **`taxa.csv`** — use one row for each listed taxon. Keep names and categories
  as they appear in the source. Fill in the island only when the source names
  it.
- **`measurements.csv`** — use an existing measurement type from
  `data-src/local/measurement_types.txt`. Add a new type only after adding it
  to that file in the same pull request. Mark a printed report total with
  `is_total=yes`; do not add the total again to its component figures.
- **`corrections.csv`** — use this to correct a generated source file. Identify
  each correction by page and scientific name, and include a short note.

Then rebuild and check the local data:

```bash
uv run scripts/build_local_seed.py --offline
uv run scripts/build_local_seed.py --report report.md
uv run scripts/build_local_seed.py --check-links
```

If a species name is new, run the builder online once so it can add the result
to `data-src/local/gbif_matches.csv`. Commit that file with your dataset.

Beaches and protected areas have separate source files:

```bash
uv run scripts/refresh_beaches.py
uv run scripts/refresh_protected_areas.py
```

Edit the source file, not the generated output.

## How sensitive locations are protected

Do not publish exact locations for threatened species or nesting sites.

- Use an island or a named area instead of coordinates.
- Do not repeat an approximate location as if it were exact.
- Live GBIF and iNaturalist records keep the location rules chosen by those
  sources. The API does not reveal additional coordinates.
- A beach keeps the location detail supplied by its source. If no location can
  be confirmed, the coordinates are not displayed.

If a pull request includes a precise location that could cause harm, a
maintainer may ask for a less detailed location before merging.

## Fixing or disputing a figure

Every figure should point to a dataset and source page.

1. Open an issue with the row, the source page, and what the source actually
   says. A link or screenshot is helpful.
2. If the CSV needs to be corrected, open a pull request. For files regenerated
   by a script, place the correction in `corrections.csv`.
3. If a source is wrong or two sources disagree, keep both values. The API
   does not choose a winner and does not merge them into one status.

## Contributing code

```bash
uv sync
uv run pytest
uv run pytest tests/test_routes.py
uv run pytest -k checklist
uv run ruff check .
uv run mypy
uv run main.py
```

- Add a test for every new route or bug fix.
- Tests should not use the internet. Reuse or add a test adapter for external
  sources.
- Run the full test suite and lint checks before pushing.
- Rebuild local data with
  `uv run scripts/build_local_seed.py --offline`, then commit the changed
  output, version, and changelog together.
- Add only read-only `GET` endpoints. Do not add accounts, user sessions, or
  data-writing endpoints.
- Keep existing routes under `/v1` compatible. A breaking change needs a new
  version. Follow [docs/API_VERSIONING.md](docs/API_VERSIONING.md).
- Deprecated routes should be announced for at least six months with
  `Deprecation`, `Sunset`, and `Link` headers.
- If code calls an external source, report its source name through
  `clients.get_json` so the health information can identify failures.

## Repository layout

- `app/` — API code, schemas, cache, monitoring, and bundled data
- `static/` — homepage and dashboard
- `data-src/` — source CSV and JSON inputs
- `app/data/` — generated data files
- `scripts/` — data builders and extractors
- `db/` — local database builder
- `docs/` — screenshots and API version policy
- `tests/` — automated tests
- `RATIONALE.md` — reasons behind the API's design

## Contact

Open an issue on GitHub:
<https://github.com/thypirate/biodiv-cv/issues>.
