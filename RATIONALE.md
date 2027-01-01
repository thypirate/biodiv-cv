# Rationale for the biodiv-cv improvements

Notes for the changes taken from `PROJECT-IMPROVEMENTS.md` that apply to this
repository. Sections 1, 2 and 4 of `PROJECT-IMPROVEMENTS.md` cover other repositories.

## 1. Observations return the exact slice

**Problem.** iNaturalist returns numbered pages. With `limit=3`, page 1 holds
records 0–2 and page 2 holds records 3–5. The route found the page with
`offset // limit + 1` and returned the whole page. So `limit=3&offset=2`
asked for page 1 and returned records 0, 1, 2 while reporting `offset=2`. An
export that walks the pages would repeat records.

**Change.** `app/routers/occurrences.py::observations` splits the offset with
`divmod` into a page and a position. It drops the records before the
position. If the slice needs more records than the page has left, it asks for
the next page and takes only what is missing.

**Why it is safe.**

- Aligned requests still make one source call. A second call happens only
  when the slice crosses a page boundary.
- The response keeps the original `offset`, `limit` and page links.
- With two pages, `retrieved_at` is the older timestamp. If either page has
  none, it is null instead of a guess.
- Live data can change between requests, so a paged export is only a view at
  one moment. A comment in the route says this.

**Test.** `test_exact_observation_slice` covers six offsets: on a boundary,
inside a page, crossing a boundary, near the end, the last record, and past
the end. It checks the ids, the pages requested, `end_of_records` and the
`next` link.

## 2. `/v1/species/top` cost and failure reporting

### Reuse the facet count

**Problem.** The endpoint already gets each species with its count from the
GBIF ranking. Then `_build_detail` asked GBIF for the count again, and the
loop replaced it with the ranking count. On a cold cache a top-50 request
made 50 extra calls. A failed extra call could also drop a species from the
list.

**Change.** `_build_detail` takes an optional `known_count`. When it is set,
the function skips `gbif.occurrence_count`. The `top` endpoint passes the
ranking count and no longer overwrites it.

**Why it is safe.**

- The check is `known_count is None`, so a real count of 0 stays 0.
- The slot in `asyncio.gather` is kept with the existing `_none()` helper, so
  the other results keep their positions.
- `/v1/species/{key}` and `/v1/species/resolve` do not pass `known_count`, so
  they still fetch their own count.

**Test.** `test_top_reuses_facet_count` runs the endpoint with a count of 0
and with 1078. It checks the response count and that `occurrence_count` is
never awaited.

### Bound concurrent detail builds

**Problem.** Each detail build fans out to several sources: GBIF species and
vernacular names, IUCN status, and the local database. `top` started a build
for every ranked species at once with `asyncio.gather` and no limit. A top-50
request could send more than 100 upstream calls in one burst and trip upstream
rate limits.

**Change.** `top` creates an `asyncio.Semaphore` with a limit of
`_TOP_CONCURRENCY` (8) and holds it around each detail build. At most eight
species build at the same time per request; the rest wait for a free slot.

**Why it is safe.**

- The semaphore is created per request, so one slow request does not block
  other requests. The bound is per request, not per process.
- Results still come back in ranking order. The code pairs each ranking row
  with its outcome by position, so a skipped or failed entry does not shift
  the others.
- The other species routes call `_build_detail` directly and are not affected.

**Test.** `test_top_bounds_concurrent_detail_builds` requests 20 species and
checks that peak concurrent detail calls stay above 1 and at or below
`_TOP_CONCURRENCY`.

### Light ranking items

**Problem.** A ranking only needs the name and the record count. It returned
the full `SpeciesDetail`, which also fetches vernacular names, IUCN status
and national protection for every species.

**Change.** The route takes `fields=full|light` (default `full`). With
`fields=light`, each item is a `SpeciesRanking` with `gbif_key`,
`scientific_name`, `canonical_name`, `authorship`, `rank`,
`occurrence_count_cv` and `_links`. The route calls only
`gbif.species_detail` and skips the enrichment and local lookups. The count
still comes from the ranking facet.

**Why it is safe.**

- The default response keeps the full detail shape for existing clients.
- The light path uses the same cached `gbif.species_detail` call, so it still
  shares cache entries with the other routes.
- A missing GBIF detail fails the same way as the full path, so the key goes
  to `unavailable`.

**Test.** `test_top_light_fields_skip_enrichment` checks the exact light field
set, the ranking count, and that `vernacular_names` and `iucn_category` are
not awaited.

### Report failed species keys

**Problem.** When one species failed to load, the route filtered it out and
returned the rest with no sign that a ranked species was missing.

**Change.** The response is a `SpeciesTop` object with `results` and
`unavailable`. A build that fails (for example a 404 for a missing GBIF
detail or a 502 from a failed upstream call) adds its key to `unavailable`
in ranking order. The other species still return.

**Why it is safe.**

- `asyncio.gather(..., return_exceptions=True)` keeps every outcome, and the
  loop checks each one instead of discarding exceptions silently.
- A failure affects only its own entry. The rest of the ranking is returned.

**Test.** `test_top_reports_species_keys_that_fail_to_load` returns one
missing detail and one upstream error, and checks that `unavailable` lists
both keys in order while the good species stays in `results`.

## 3. Homepage preview

**Problem.** `static/index.html` had one paragraph and a broken example link:
the text said `edwardsii`, but the link requested `edwardsiis`.

**Change.** The page has a search box that calls `/v1/checklist?q=...`, a
local route that works during an upstream outage. One plant is shown once
with each of its source records: dataset title linked to its source page,
published status, and page number. Titles and links come from `/v1/sources`,
matched by `dataset_id`. Both records stay visible because a legal list and a
research assessment answer different questions.

The page also has an expandable note for the status codes, links for
developers (Copy request, View JSON, API docs), and a "No local records
found" state with a GBIF search link. A missing checklist entry says little
about whether a species occurs on an island. The example link is corrected.
The page is still one static file with no build step.

**Test.** `test_homepage_serves_search_page` checks that `/` is served, that
the page targets `/v1/checklist`, and that the example link uses `edwardsii`.
`test_homepage_offers_a_gbif_search_when_there_are_no_local_records` checks
the empty state message and the GBIF search link.

## 4. Shareable homepage searches

**Problem.** The homepage did not change its URL. A search result could not
be shared, and the Back button left the page.

**Change.** On load the page reads `q` from the address and puts it in the
search box. Each search writes `?q=<query>` to the address with
`history.pushState`, so a link opens the same search and Back returns to the
previous one. A `popstate` listener reads `q` again and runs the search
without adding a new history entry. The first load uses `replaceState`, so
Back does not return to an empty search.

**Test.** `test_homepage_syncs_the_query_with_the_url` checks that the page
reads `q` from the address, uses `pushState` and `replaceState`, and listens
to `popstate`. `test_homepage_clears_an_empty_query_from_the_url` checks that
an empty search removes `?q=` from the address.
An empty search also removes the `href` from the view JSON link, so the link
never points to an old search. `test_homepage_clears_view_json_link_on_an_empty_search`
checks this.

Each search takes a new token. When a fetch returns, the page drops the
result if a newer search has started, so a slow answer cannot overwrite newer
results. `test_homepage_ignores_a_stale_search_response` checks the token.

## 5. OpenAPI response examples

**Problem.** `/openapi.json` and `/docs` described the response shapes but
showed no example values. A reader had to call a route to see what the JSON
looks like.

**Change.** `app/openapi_examples.py` holds one example for each of these
routes: `/v1/checklist`, `/v1/checklist/statuses`, `/v1/species/{key}`,
`/v1/species/search`, `/v1/species/top` and `/v1/observations`. Each route in `app/routers/` passes its example in the
`responses` argument. The schema stays in place, and the example sits beside
it. The examples use real taxa from the bundled data.

**Test.** `test_openapi_response_examples_match_the_response_models` checks
that each route has both a schema and an example in `/openapi.json`. It also
checks that each example passes the route's response model.

## 6. Homepage accessibility

**Problem.** The page had some labels and a `role="status"` status line, but no
other screen-reader cues and no visible focus style. A keyboard user could tab
through it, but the focus ring depended on the browser.

**Change.** The search form is a named `role="search"` landmark. The status
line keeps `role="status"`, `aria-live="polite"` and gains `aria-atomic="true"`
so the whole message is read. The results section is marked `aria-busy` while
a search runs. A `:focus-visible` rule gives a clear outline. The page uses
only native controls (form, input, button, links, details), so no key handlers
were needed.

**Test.** `test_homepage_controls_have_labels_and_landmarks`,
`test_homepage_status_is_a_live_region` and
`test_homepage_marks_the_results_busy_while_searching` check the markup and the
busy attribute strings in the served HTML.

## 7. Homepage retry button

**Problem.** When a search failed, the page only showed "The search failed.
Please try again." The reader had to press Search again, and there was no clear
control for that.

**Change.** A hidden `Try again` button sits below the status line. A failed
search shows it. A new search hides it. A click moves focus back to the search
input and runs the same query again, without a new history entry.

**Test.** `test_homepage_offers_a_retry_button_when_a_search_fails` checks the
button markup and the show/hide and click strings in the served HTML.

## 8. Cache stampede lock

**Problem.** When a cached key went stale or was missing, every parallel
request for it called the upstream. A burst of traffic on one key could send
a burst of upstream calls.

**Change.** `app/cache.py` keeps one future per key being fetched. A request
that misses or finds a stale entry and finds no future becomes the caller:
it calls the upstream, stores the result, then resolves the future. Other
requests for the same key wait on that future and get the same value. If the
upstream fails they get the same error, or the same stale value when one
was stored, so each waiter does not try the upstream again. The future is
removed when the call ends. The store is awaited before the future is
resolved, so a waiting request never sees the old entry.

Across replicas, the caller takes a short-lived lock in Redis with
`SET NX EX` (`acquire_lock`) and removes it with a compare-and-delete script
(`release_lock`), so it only removes its own lock. A replica that does not get
the lock polls Redis for the value the holder stores, and calls the upstream
itself if the lock is still held when its life ends. When Redis cannot answer,
the lock is treated as taken, so a call still runs without the lock.

**Test.** `test_parallel_requests_for_an_expired_key_make_one_upstream_call`
and `test_parallel_misses_share_one_upstream_call` send five parallel calls
and check one upstream call and the same result for all five.
`test_waiting_requests_share_a_failed_upstream_call` and
`test_waiting_requests_share_the_stale_value_when_the_upstream_fails` check
that waiters share the error or the stale value without a second call.
`test_a_failed_call_clears_the_flight` checks that a failed call leaves no
future behind and that the next call works.

## 9. Source provenance and detail routes

**Problem.** `LocalDataset` already stored `publisher`, `citation`,
`temporal_coverage` and `notes`, but `/v1/sources` returned none of them. The
README promised a citation and a note on how each local dataset was read. A
reader also had no way to fetch one source by itself.

**Change.** `SourceInfo` now carries `publisher`, `citation`,
`temporal_coverage` and `notes`. `SourceDetail` adds `type`, `access`,
`retrieved_at` and `contact` for the full record. Upstream sources get a
publisher where it is known, such as Wikimedia Foundation for Wikipedia and
UNEP-WCMC and IUCN for Protected Planet; their citation and coverage stay
null rather than being guessed. New routes return one source
(`/v1/sources/{source_id}`), its citation (`/citation`) and its coverage
(`/coverage`). Unknown keys return 404.

**Why it is safe.**

- Local dataset values come from the bundled `datasets.json`, which is built
  from the reviewed CSVs. Nothing is inferred at request time.
- The detail routes check the upstream list first, so an upstream lookup runs
  no SQL query. A local lookup reads one row with `local_dataset` and filters
  the count queries to that dataset with `local_source_counts`.

**Test.** `test_local_dataset_detail_returns_full_provenance` checks a local
dataset detail record. `test_sources_list_exposes_citation_and_coverage`
checks the list fields for a local dataset and an upstream source.
`test_upstream_source_detail_returns_known_provenance` checks an upstream key.
`test_source_citation_and_coverage_routes` checks the citation and coverage
routes. `test_unknown_source_returns_404` checks all three routes for an
unknown key.

## 10. Publication rules in the local seed build

**Problem.** `LocalDataset.access` allows `public`, `on_request` and
`agreement`, but the seed build did not enforce it. Every current dataset is
public, so nothing stopped a future restricted dataset from being committed
and written into the public seed. Extra CSV columns were also ignored by the
schema models, so a coordinate or personal field could slip in without notice.

**Change.** `scripts/build_local_seed.py` now checks the public directory
rules before it resolves names or writes any file:

- A dataset with `access` other than `public` fails the build. The error says
  restricted raw data must stay out of git history and that only an approved
  aggregated view marked public may be added as its own dataset.
- A public dataset needs a `citation`. Publisher, licence and title are
  already required by the schema.
- Each CSV header must use only fields from `LocalDataset`,
  `ChecklistTaxon` or `Measurement` in `app/schemas.py`, plus the two legacy
  `*_label` taxon columns. A column such as `latitude` fails the build.
- A measurement with a sensitive national status (`CR`, `EN`, `VU` or `R`)
  cannot use a beach-level `location_id`; the error asks for an island or a
  protected area.
- Every measurement must have a period and a value or range.

The header check and row read share one open of each CSV. `CONTRIBUTING.md`
states the full publication rules: public data only, geographic precision,
sensitive species, minimum aggregation, publication delay, attribution,
withdrawal and approved fields. Restricted raw data stays outside the
repository and its git history.

**Why it is safe.**

- The checks run before any seed file is written, so a bad dataset cannot
  replace a good seed.
- The bundled data still passes: the only local rows with a `location_id` for
  a sensitive species point at a protected area, not a beach.
- The existing schema stays the source of truth for allowed fields. Unknown
  columns are errors, not silent drops.

**Test.** `test_build_rejects_a_non_public_dataset`,
`test_build_rejects_unapproved_columns`,
`test_build_requires_a_citation_for_public_datasets` and
`test_build_rejects_beach_location_for_sensitive_species` each build a small
temporary source tree and check the error. The offline rebuild still
reproduces the committed seed byte for byte.

## 11. GeoJSON endpoints

**Problem.** Map clients had to read occurrence coordinates one record at a
time and had no polygon layer for protected areas. Protected areas carried a
bbox and centroid but not their source polygon.

**Change.** Three plain GeoJSON routes were added, using the existing fields:

- `GET /v1/occurrences/geojson` returns a `FeatureCollection` of Points with
  the same filters as `/v1/occurrences`: `taxon_key`, `scientific_name`, `q`,
  `year`, `island`, `has_coordinate` and `basis_of_record`. The `island`
  filter was added to `/v1/occurrences` too and is passed to GBIF as its
  `island` search parameter. Records without coordinates are left out. The
  collection carries `total`, `limit`, `offset` and `retrieved_at`.
- `GET /v1/occurrences/clusters` takes the same filters plus `cell_size`.
  It groups one GBIF page of georeferenced records by grid cell and returns
  one Point per cell at the mean coordinates, with a `count` property. The
  description says that `total` is the full GBIF match count, not the number
  of clustered rows.
- `GET /v1/protected-areas/geojson` takes the island, designation and marine
  filters. It requests WDPA geometry with `with_geometry=true` when a token is
  set. If a source polygon is present, it is used and marked as `polygon` in
  `properties.geometry_source`. Otherwise the bbox is drawn as a rectangle and
  marked as `bbox`; a centroid Point or null geometry are the last fallbacks.

All three routes share one filter dependency in
`app/routers/occurrences.py`, so the query parameters and name resolution stay
in one place. No RTree index or Shapely was added because no route filters by
polygon containment yet.

**Why it is safe.**

- GeoJSON coordinates are `[longitude, latitude]`, and occurrence records are
  converted with the existing `gbif.to_occurrence` normaliser.
- The bbox fallback is labelled in the response, so a client does not mistake
  it for an official boundary.
- The seed keeps serving without a WDPA token; the existing protected-area
  routes are not affected. `ProtectedArea.geometry` is optional.

**Test.** `test_occurrences_geojson_returns_map_features` checks the filters,
point geometry and skipped records without coordinates.
`test_occurrence_clusters_group_nearby_points` checks the grid grouping and
counts. `test_protected_areas_geojson_uses_bbox_when_no_polygon` checks the
bbox fallback, and `test_protected_areas_geojson_uses_source_polygon` checks a
source polygon. `test_occurrences_resolve_name_to_taxon_key` also checks the
`island` filter.

## 12. Island species, island stats and place species

**Problem.** Islands existed as reference data, but a client could not list
the species recorded on one island or read counts for it. Beaches could not be
filtered by island. A protected area could not say which species local
measurements name for it.

**Change.**

- `GET /v1/islands/{id}/species` merges bundled local records that name the
  island (measurements with `island_id` and checklist taxa that list the island)
  with the top GBIF species for the island's name. GBIF species names come from
  the cached species detail, with at most eight calls in flight. Each item keeps
  its GBIF count, local measurement count and dataset ids separate. If GBIF
  fails, the local items still return and `unavailable_sources` says `gbif`.
  GBIF supplies at most `limit` top species, so `total` counts the returned
  items only and `gbif_capped` is true when GBIF hit the limit and more may
  exist. The fields `gbif_limit` and `gbif_capped` make the cap visible.
- `GET /v1/islands/{id}/stats` combines GBIF occurrence count for the island
  name with local measurement totals, local species count, bundled protected
  areas and beaches that name the island. GBIF is optional, like the national
  stats route.
- `GET /v1/beaches?island=` filters the beach list by island id or name.
- `GET /v1/protected-areas/{id}/species` lists species named in bundled local
  measurements whose `location_id` is that area.

**Why it is safe.**

- Island membership uses each source's own island field (beach island link,
  protected area island, measurement `island_id`, checklist `islands`) and
  GBIF's `island` search parameter. No island polygon layer is bundled, so no
  membership is invented from a bounding box.
- Protected area species use the same explicit `location_id` link. Polygon
  containment is not used because protected area boundaries are not bundled.
- Local groups never merge with GBIF counts: each keeps its own field, and
  local datasets stay listed.
- The routes add three small database queries; existing routes and the SQLite
  schema are unchanged.

**Test.** `test_beaches_filter_by_island` checks the id and name filters.
`test_island_species_returns_local_and_gbif_records` checks the merged list,
counts, links and a local-only and a GBIF-only species.
`test_island_species_survives_gbif_failure` checks the partial result.
`test_island_species_reports_when_the_gbif_list_is_capped` checks the cap
fields and that `total` counts the returned items.
`test_island_stats_reports_local_and_gbif_counts` and
`test_island_stats_survives_gbif_failure` check the island indicators.
`test_protected_area_species_lists_linked_local_measurements` checks the area
species route. `test_island_checklist_species_matches_whole_island_ids` checks
whole-id island matching in the SQL query.

## 13. Analytics series and indicators

**Problem.** `/v1/measurements` returned a flat list. A client could not get a
series over time or island indicators, and figures with different scopes could
be summed by mistake: TAOLA+ counts the whole island, while the Turtle
Foundation counts only its monitored beaches.

**Change.**

- `Measurement` now carries `spatial_scope` (`national`, `island_wide`,
  `protected_area`, `monitored_beaches`, `site` or `marine`), `coverage`,
  `survey_method` and `series_id`. All bundled measurement CSVs state these
  fields, and the INE extractor writes them too. `survey_method` stays blank
  because the bundled sources do not state a method.
- The seed build rejects a `series_id` that mixes a different scope, method,
  species, type or unit.
- Five routes under `/v1/analytics` read the bundled SQLite data:
  - `timeseries` filters by island, species, type, `from` and `to`, and groups
    points by `series_id`, so scopes stay apart. Source totals are left out
    unless `include_totals=true`.
  - `species-richness` returns whole-island species and endemic totals.
  - `endemism` returns island endemic counts, their share of the island total,
    and national figures kept separate by dataset.
  - `conservation` groups national list taxa by their printed category and
    returns the bundled threat indicators.
  - `seasonality` reads the months from reported date intervals such as
    `2023-06/2023-10`. The sources publish no monthly counts, so the response
    says the seasons are coverage, not counts per month.

**Why it is safe.**

- Series join only on equal `series_id`. A row with no `series_id` gets a key
  built from its scope, place, type, unit, species and group, so it cannot
  join another scope by accident.
- Totals remain flagged and are excluded by default, as on `/v1/measurements`.
- All routes read the bundled database only and set `retrieved_at` from the
datasets they used. No new external calls were added.

**Test.** `tests/test_analytics.py` checks each route: scope separation and
period filters for `timeseries`, total exclusion, island richness,
endemism shares and national series, conservation categories and indicator,
and season months. `test_measurements_state_scope_and_series` checks the
formal fields on every bundled row, and
`test_build_rejects_a_series_mixing_scopes` checks the build guard.

**Source wording and country guard.** `spatial_scope`, `coverage` and
`series_id` were checked against each source. The livro-branco forest figures
cover the forested areas of the five Natural Parks, not only Santiago and Fogo;
the Turtle Foundation coverages now quote the report's wording (30 km, 35 km,
beaches of Boa Vista, 3.4 kilometres of beach, and so on). Carcasses removed
over 15 km in 2023 and over around 70 km across 2023-2024 are separate series.
The build now rejects a national figure with an `island_id`, or a non-national
figure with the country label `Cabo Verde`. The island species-richness and
endemism routes accept only known island ids with whole-island scope and no
country label; national figures stay in the endemism `national` list.
`test_island_indicators_never_use_country_level_figures`,
`test_build_rejects_a_country_figure_marked_as_an_island` and
`test_build_rejects_a_national_figure_with_an_island_id` check this.

## 14. Marine sources and taxonomy-independent name matches

**Problem.** Cabo Verde is an island country, but the API had no marine
source. OBIS records were missing, and marine names had no check outside the
GBIF backbone. The GBIF match API also returned a match type and confidence
that the API threw away, so `/v1/species/resolve` treated a genus-level
HIGHERRANK match as if it were a confirmed species.

**Change, marine sources.**

- `app/sources/obis.py` queries OBIS occurrences with `areaid=36`, the OBIS
  area named Cape Verde in `/v3/area`, and normalises them to `Occurrence`
  with `source: "obis"`, an `aphia_id`, and a link to the OBIS record.
  `occurrence_count` returns the OBIS total for a name or AphiaID. OBIS pages
  by cursor (`size` and `after`), not by offset, so the route takes `after`
  and returns `next_after` as a `MarineOccurrencePage`.
- `app/sources/worms.py` does an exact WoRMS lookup (`like=false`,
  `marine_only=true`) and builds a `NameMatch` with the AphiaID, rank and
  status. WoRMS answers HTTP 204 when a name matches nothing, so
  `clients.get_json` now returns `None` for an empty body.
- `GET /v1/marine/occurrences` serves OBIS records as a
  `MarineOccurrencePage` with cursor paging.
- `GET /v1/marine/species/{name}` returns the WoRMS match, accepted name and
  AphiaID, and the OBIS record count in the same box. A higher-rank match is
  returned with `confirmed_species: false`. An OBIS failure leaves the count
  null and lists `obis` in `unavailable_sources`. The `areaid` filter replaces an earlier coarse
bounding box: the box let in records from neighbouring waters, and the live
API counts differ (`areaid=36` returned 73,594 Cape Verde records in
total, against 49,640 for the box).
- `/v1/sources` lists OBIS and WoRMS with their licences and citations. The
  OBIS note says that many records are also in GBIF.

**Why no double counting.** Both routes are cached through `cached_redis`
and never add OBIS figures to GBIF figures. The OBIS count lives in its own
`obis_occurrences_cv` field, and `/v1/occurrences` and its stats still read
GBIF only. The bounding box is coarse, and the response says so.

**Change, name matches.**

- `NameMatch` carries `match_type`, `confidence`, `rank`, `status`,
  `taxon_key` or `aphia_id`, and `confirmed_species`. It is true only for an
  EXACT or FUZZY match at species rank or below. `SpeciesDetail` gains an
  optional `name_match`, which `/v1/species/resolve` fills.
- `/v1/species/resolve` now returns 404 for a HIGHERRANK or other
  non-species match, with the rank and match type in the message, instead of
  loading the higher taxon as a species profile.
- `ChecklistTaxon` gains `gbif_confidence`, filled by the seed build. A
  HIGHERRANK checklist row no longer gets a species profile link; its species
  link points at resolve instead.

**Test.** `tests/test_marine_routes.py` covers the OBIS normaliser, the
bounding-box query, WoRMS empty and matched responses, the HTTP 204
handling, both marine routes, the higher-rank flag, the WoRMS 404, the OBIS
failure, and the source licences and overlap note. In `tests/test_routes.py`,
`test_resolve_exposes_name_match_confidence`,
`test_resolve_rejects_a_higher_rank_match` and
`test_checklist_higher_rank_match_is_not_linked_as_a_species` cover the name
match changes. `test_gbif_name_match_exposes_confidence_and_rank` covers the
GBIF helper.

## 15. Public occurrence dashboard

**Problem.** The API had a search homepage but no view of the whole country.
The review proposed a public demonstration app; the first piece is a map of
occurrence records and a country statistics panel.

**Change.** The dashboard is one more static page in this repository,
`static/dashboard.html`, served at `/dashboard` and linked from the homepage.
It calls two existing routes that need no new backend code:

- `/v1/occurrences/geojson?limit=300` feeds a MapLibre GL map (loaded from
  unpkg, pinned to version 5.24.2) over OpenStreetMap raster tiles. Points
  are drawn as a circle layer; a click opens a popup with the species name,
  year, locality, record type, the source record link and the species
  profile link.
- `/v1/occurrences/stats` fills the country stats panel: GBIF records,
  iNaturalist observations, and the by-kingdom, by-record-type and top-year
  breakdowns. When iNaturalist is unavailable, the card says so and the
  source line lists it.

**Why it is safe.**

- The page is read-only HTML and JavaScript with no build step, like the
  homepage. If `dashboard.html` is missing, `/dashboard` redirects to `/docs`.
- Upstream values are written with `textContent` and DOM nodes, never
  `innerHTML`. The source link is only set when the URL starts with `https://`.
- A failed stats or map request shows a message and a `Try again` button.
  If the MapLibre script does not load, a message says the map is
  unavailable and the stats panel still works.
- The map covers at most 300 records because that is the API limit; the
  note says how many records are shown of the total.

**Test.** `tests/test_dashboard.py` checks the route, the homepage link,
the MapLibre asset URLs, the two API calls, the named regions and live status
lines, `textContent` use, the failure messages and retry buttons, and the
stats fields read by the panel.

## 16. Protected Planet removed

**Problem.** The [Protected Planet terms](https://www.protectedplanet.net/en/legal),
read on 2027-01-01, do not fit a public API. This is a plain reading, not legal
advice:

- No redistribution of the data, in whole or in part, including through web
  services. The JSON and GeoJSON endpoints would do that.
- No sub-licensing, also inside derivative works, so the data could not be
  passed on to API users under open terms.
- No commercial use, and a public API cannot control who calls it.

Setting one token would have made the public endpoints serve that data. The
service never had a token, so the code never ran in production and removing it
loses nothing. It was also the only upstream that took a secret in the URL.

**Change.** The source module, its settings, the WDPA crosswalk script and the
`protected-planet` entry in `/v1/sources` are gone. Protected areas come only
from the bundled INGT dataset, as they already did on the live site. Sections
9 and 11 describe the earlier behaviour.

**Why it is safe.** Protected-area responses are unchanged. `wdpa_id`,
`iucn_category`, `marine`, `geometry` and the `marine` filter stay, because
removing them would break the `v1` contract. `/v1/sources/protected-planet`
now answers 404.

**Way back.** The code is in git history. Restore it only with written
permission from UNEP-WCMC; a token alone is not enough. Linking to Protected
Planet pages is still fine.

**Test.** `test_sources_lists_licences` checks that the source is gone.
`test_protected_areas_geojson_uses_source_polygon` keeps the polygon branch
covered with a patched row.

## 17. Optional OpenTelemetry tracing

**Problem.** `/health` counts events since the last restart. It cannot show why
one request was slow, or which upstream it waited for.

**Change.** `app/telemetry.py` sends traces over OTLP when
`OTEL_EXPORTER_OTLP_ENDPOINT` is set. Three places create spans: the request
middleware, `cached_redis` and `get_json`. Three GBIF calls had no source name
and counted as `upstream` in `/health`; they now count as `GBIF`.

**Why our own spans.** The automatic packages are in beta and record full URLs,
user agents and peer addresses. They also add a trace header to upstream calls.
Our spans hold a fixed list of attributes and no data about the caller.

**Why it is safe.** With no endpoint, every hook does nothing. A setup error is
logged and the API starts anyway. Shutdown waits 5 seconds at most for the last
spans, because the library alone can take 30.

**Test.** `tests/test_telemetry.py` checks the exact attributes, that a marker
sent in the query, user agent or an exception never reaches a span, the
parent links, each cache result and the shutdown limit.

## 18. Species card and dashboard search

**Problem.** A homepage search listed local records but said nothing about the
species. The dashboard showed 300 records of any species, with no way to choose
one.

**Change.** The homepage shows a card from `/v1/species/resolve` above the local
records. The dashboard has a search that loads the records of one species from
`/v1/occurrences` and uses them for the map, a list and a photo grid. Both pages
fall back to the first species in `/v1/checklist`, because GBIF knows scientific
names only. Occurrence records have a new `photos` field with the author and
licence of each photo. `media` is unchanged.

**Credits.** A photo is not always under the licence of its record, or of the
article that it illustrates. The card links a Wikipedia image to its page on
Commons and leaves out files from elsewhere, which may not be free. The
dashboard leaves out photos with no author or no Creative Commons licence.

**Synonyms.** GBIF counts records under the accepted name, so an old name such as
Testudo caretta found none. Species now carry `accepted_key` and `accepted_name`,
and both pages move to the accepted species and say so. Local rows that are only
a genus are never offered as the closest match.

**Limits.** The dashboard loads 1,200 records by itself and more on request,
because the route allows 20 requests a minute. Photos load from their own sites,
which see the address of the visitor.

**Map fix.** The page waited for the `load` event again when the map was busy,
and that event fires once. The layer is now added once and only its data changes.

**Test.** `tests/test_dashboard.py`, the homepage tests in `tests/test_routes.py`
and the photo tests in `tests/test_normalizers.py`.
