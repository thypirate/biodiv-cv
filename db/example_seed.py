#!/usr/bin/env python3
"""Build a SQLite copy of everything the API bundles.

  uv run python -m db.example_seed                  # writes db/cvbio.sqlite3
  uv run python -m db.example_seed --db /tmp/x.db   # somewhere else
  uv run python -m db.example_seed --check          # verify, write nothing

The path can also come from `CVBIO_SQLITE_PATH`, so a deployment can move the
database without editing the Dockerfile; `--db` wins over it.

The file is a **derived artifact**, never a source of truth: every row comes
from `app/data/` (islands, protected areas, beaches and the local-data seed in
`app/data/local/`), which in turn comes from `data-src/local/` via
`scripts/build_local_seed.py`. Nothing here is fetched at runtime, so the build
is deterministic and offline — the same inputs always give the same database.

The API itself does not read this file. It exists so the same data can be
queried with SQL, joined across tables and handed to tools that expect a
database rather than JSON.

Writing is atomic: the database is built at a temporary path and moved into
place only once it is complete and verified, so an interrupted run never leaves
a half-written file where a reader expects a good one.

**On Railway**, containers have an ephemeral filesystem: anything written at
runtime is lost on redeploy, and with more than one replica each would hold its
own copy. Because this database is derived from files already in the image, the
Dockerfile builds it at *image build* time and treats it as read-only:

    COPY db ./db
    RUN python -m db.example_seed --db /app/db/cvbio.sqlite3

That keeps it immutable, identical across replicas and free of boot-time cost,
and a bad build fails the build rather than the deploy. The build runs before
the image drops to the `app` user, and the `chown -R app:app /app` that follows
leaves the file readable at runtime.

Only reach for a Railway volume if something starts *writing* to this database,
which would make it state the service owns — a different design, and one the
project boundaries in CLAUDE.md currently rule out. If that day comes, the
shape that works (as used in the tech-cases project) is:

  * mount a volume at `/data`;
  * set `CVBIO_SQLITE_PATH=/data/cvbio.sqlite3`;
  * set `RAILWAY_RUN_UID=0` — **volumes mount as root**, and this image runs as
    uid 10001 (`app`), which otherwise cannot write to the mount point;
  * keep one replica, since replicas do not share a volume;
  * move the build out of the Dockerfile and into the start command, ahead of
    uvicorn, so the deploy fails if seeding fails:
    `python -m db.example_seed && exec uvicorn ...`.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.data.reference import (
    ISLANDS,
    local_datasets,
    local_measurements,
    local_taxa,
    protected_areas,
)

# `--db` beats the env var, which beats the repo-local default. The env var is
# what lets a deployment point this at a mounted volume without a code change.
DEFAULT_DB = Path(os.environ.get("CVBIO_SQLITE_PATH") or ROOT / "db" / "cvbio.sqlite3")
BEACHES = ROOT / "app" / "data" / "beaches.json"
# Written by scripts/enrich_wdpa.py; optional, and absent by default.
CROSSWALK = ROOT / "app" / "data" / "wdpa_crosswalk.json"

SCHEMA = """
CREATE TABLE islands (
    id              TEXT PRIMARY KEY,                 -- slug, e.g. 'santo-antao'
    name            TEXT    NOT NULL,                 -- 'Santo Antão'
    capital         TEXT,                             -- nullable (e.g. Santa Luzia)
    island_group    TEXT    NOT NULL
                    CHECK (island_group IN ('Barlavento', 'Sotavento')),
    area_km2        REAL    NOT NULL,
    highest_point_m INTEGER NOT NULL,
    inhabited       INTEGER NOT NULL CHECK (inhabited IN (0, 1)), -- boolean
    payload         TEXT NOT NULL
);

CREATE TABLE sources (
    id          TEXT PRIMARY KEY,                     -- 'wdpa' or 'ingt'
    name        TEXT NOT NULL,                        -- 'World Database on Protected Areas'
    description TEXT,
    url         TEXT,
    access      TEXT,
    license     TEXT,
    type        TEXT NOT NULL CHECK (type IN ('protected_areas', 'species', 'other')),
    retrieved_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sites (
    id          TEXT PRIMARY KEY,
    island_id   TEXT REFERENCES islands(id),
    name        TEXT NOT NULL,                        -- 'Reserva Natural Serra Negra'
    description TEXT,                                 -- designation (PA) / sand (beach)
    kind        TEXT,                                 -- 'protected_area' | 'beach'
    latitude    REAL,
    longitude   REAL,
    wdpa_id     INTEGER,                              -- set only for WDPA-sourced rows
    legal_instrument     TEXT,                        -- establishing/regulating decree
    legal_instrument_url TEXT,
    url         TEXT,
    data_quality TEXT NOT NULL DEFAULT 'ingt'
                 CHECK (data_quality IN ('ingt', 'wdpa')),
    iucn_category        TEXT,
    marine               INTEGER CHECK (marine IN (0, 1)),   -- WDPA only; NULL for INGT rows
    area_ha              REAL,
    reported_area_km2    REAL,
    year_established     INTEGER,
    payload              TEXT NOT NULL
);

CREATE TABLE beach_sources (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url  TEXT NOT NULL
);

-- Local data: documents held outside GBIF/iNaturalist/IUCN. One row per
-- dataset, and every taxon and measurement points back at the one it came
-- from, so provenance survives the trip into SQL.
CREATE TABLE local_datasets (
    dataset_id  TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    publisher   TEXT NOT NULL,
    url         TEXT,
    type        TEXT NOT NULL,
    license     TEXT NOT NULL,
    access      TEXT,
    citation    TEXT,
    temporal_coverage TEXT,
    retrieved_at TEXT,
    contact     TEXT,
    notes       TEXT,                                 -- how it was read, what was left out
    version     TEXT,                                 -- dataset version, e.g. '1.0.0'
    changelog   TEXT,                                 -- contents of the dataset's CHANGELOG.md
    payload     TEXT NOT NULL
);

CREATE TABLE local_taxa (
    rowid_          INTEGER PRIMARY KEY,
    dataset_id      TEXT NOT NULL REFERENCES local_datasets(dataset_id),
    verbatim_name   TEXT NOT NULL,                    -- exactly as the source prints it
    scientific_name TEXT NOT NULL,
    authorship      TEXT,
    rank            TEXT,
    kingdom         TEXT,
    family          TEXT,
    vernacular_pt   TEXT,
    vernacular_kea  TEXT,
    islands         TEXT,                             -- ';'-separated island ids
    establishment_means TEXT,
    endemism        TEXT,
    national_status TEXT,                             -- code as printed (CR, R, I, LR, PA…)
    national_status_label TEXT,
    national_status_source TEXT,
    status_criteria TEXT,
    previous_status TEXT,
    legal_protection TEXT,
    gbif_usage_key  INTEGER,                          -- resolved at build time
    gbif_match_type TEXT,
    accepted_name   TEXT,
    inat_taxon_id   INTEGER,
    source_section  TEXT,
    source_page     INTEGER,
    payload         TEXT NOT NULL
);

CREATE TABLE local_measurements (
    measurement_id  TEXT PRIMARY KEY,
    dataset_id      TEXT NOT NULL REFERENCES local_datasets(dataset_id),
    event_date      TEXT,                             -- ISO date or interval
    island_id       TEXT REFERENCES islands(id),
    location_id     TEXT,                             -- a sites.id where one fits
    location_label  TEXT,
    scientific_name TEXT,
    gbif_usage_key  INTEGER,
    measurement_type TEXT NOT NULL,
    measurement_value REAL,
    value_min       REAL,
    value_max       REAL,
    value_qualifier TEXT,
    measurement_unit TEXT,
    taxonomic_group TEXT,
    is_total        INTEGER NOT NULL DEFAULT 0        -- the source's own total: never sum with its parts
                    CHECK (is_total IN (0, 1)),
    measurement_remarks TEXT,
    source_section  TEXT,
    license         TEXT,
    payload         TEXT NOT NULL
);

CREATE INDEX idx_sites_island ON sites(island_id);
CREATE INDEX idx_sites_kind ON sites(kind, id);
CREATE INDEX idx_taxa_dataset ON local_taxa(dataset_id);
CREATE INDEX idx_taxa_gbif ON local_taxa(gbif_usage_key);
CREATE INDEX idx_taxa_status ON local_taxa(national_status);
CREATE INDEX idx_measurements_dataset ON local_measurements(dataset_id);
CREATE INDEX idx_measurements_type ON local_measurements(measurement_type);
CREATE INDEX idx_measurements_island ON local_measurements(island_id);
PRAGMA user_version = 2;
"""

# The upstreams, described once. `local_datasets` carries the local ones.
UPSTREAM_SOURCES = [
    ("gbif", "Global Biodiversity Information Facility", "Occurrences, species and taxonomy",
     "https://www.gbif.org", "public", "Per-dataset (CC0 / CC BY / CC BY-NC)", "species"),
    ("inaturalist", "iNaturalist", "Community observations, common names, photos",
     "https://www.inaturalist.org", "public", "Per-observation (CC0 / CC BY / CC BY-NC)", "species"),
    ("wikipedia", "Wikipedia REST API", "Species descriptions",
     "https://en.wikipedia.org", "public", "CC BY-SA 4.0", "other"),
    ("ingt", "Rede de Áreas Protegidas de Cabo Verde (INGT)", "The 47 official protected areas",
     "https://metadados-ingt.gov.cv/geonetwork/srv/api/records/09bc0aac-3569-4095-85fe-e2516c2e00a4",
     "public", "CC-BY-4.0", "protected_areas"),
    ("protected-planet", "Protected Planet (WDPA)", "Protected areas; overrides INGT when a token is set",
     "https://www.protectedplanet.net", "token required", "WDPA Terms of Use (non-commercial)",
     "protected_areas"),
]


def _crosswalk() -> dict:
    if CROSSWALK.exists():
        return json.loads(CROSSWALK.read_text(encoding="utf-8"))
    return {}


def _seed(connection: sqlite3.Connection) -> dict[str, int]:
    connection.executescript(SCHEMA)

    connection.executemany(
        "INSERT INTO islands VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                i.id, i.name, i.capital or None, i.group, i.area_km2, i.highest_point_m,
                int(i.inhabited), json.dumps(i.model_dump(mode="json"), ensure_ascii=False),
            )
            for i in ISLANDS
        ],
    )
    connection.executemany(
        "INSERT INTO sources (id, name, description, url, access, license, type) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        UPSTREAM_SOURCES,
    )

    crosswalk = _crosswalk()
    areas = protected_areas()
    connection.executemany(
        "INSERT INTO sites (id, island_id, name, description, kind, latitude, longitude, wdpa_id,"
        " legal_instrument, legal_instrument_url, url, data_quality, iucn_category, marine,"
        " area_ha, reported_area_km2, year_established, payload)"
        " VALUES (?, ?, ?, ?, 'protected_area', ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                area.id,
                _island_id(area.island),
                area.name,
                area.designation,
                area.coordinates.latitude if area.coordinates else None,
                area.coordinates.longitude if area.coordinates else None,
                (crosswalk.get(area.id) or {}).get("wdpa_id"),
                area.legal_instrument,
                area.legal_instrument_url,
                area.data_quality,
                (crosswalk.get(area.id) or {}).get("iucn_category"),
                _as_bool((crosswalk.get(area.id) or {}).get("marine")),
                area.area_ha,
                area.reported_area_km2,
                getattr(area, "year_established", None),
                json.dumps(area.model_dump(mode="json"), ensure_ascii=False),
            )
            for area in areas
        ],
    )

    beaches = json.loads(BEACHES.read_text(encoding="utf-8"))
    connection.executemany(
        "INSERT INTO sites (id, island_id, name, description, kind, latitude, longitude,"
        " data_quality, payload) VALUES (?, ?, ?, ?, 'beach', ?, ?, 'ingt', ?)",
        [
            (
                beach["id"],
                _island_id((beach.get("island") or {}).get("name")),
                beach["name"],
                beach.get("sand"),
                (beach.get("coordinates") or {}).get("latitude"),
                (beach.get("coordinates") or {}).get("longitude"),
                json.dumps(beach, ensure_ascii=False),
            )
            for beach in beaches
        ],
    )

    beach_sources = json.loads((ROOT / "app" / "data" / "beach_sources.json").read_text(encoding="utf-8"))
    connection.executemany(
        "INSERT INTO beach_sources (id, name, url) VALUES (?, ?, ?)",
        [(source_id, source["name"], source["url"]) for source_id, source in beach_sources.items()],
    )

    connection.executemany(
        "INSERT INTO local_datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                d.dataset_id, d.title, d.publisher, d.url, d.type, d.license, d.access,
                d.citation, d.temporal_coverage, d.retrieved_at, d.contact, d.notes,
                d.version, d.changelog,
                json.dumps(d.model_dump(mode="json"), ensure_ascii=False),
            )
            for d in local_datasets()
        ],
    )
    connection.executemany(
        "INSERT INTO local_taxa (dataset_id, verbatim_name, scientific_name, authorship, rank,"
        " kingdom, family, vernacular_pt, vernacular_kea, islands, establishment_means, endemism, national_status,"
        " national_status_label, national_status_source, status_criteria, previous_status, legal_protection,"
        " gbif_usage_key, gbif_match_type, accepted_name, inat_taxon_id, source_section,"
        " source_page, payload)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                t.dataset_id, t.verbatim_name, t.scientific_name, t.authorship, t.rank, t.kingdom,
                t.family, t.vernacular_pt, t.vernacular_kea, ";".join(t.islands) or None, t.establishment_means,
                t.endemism, t.national_status, t.national_status_label, t.national_status_source, t.status_criteria,
                t.previous_status, t.legal_protection, t.gbif_usage_key, t.gbif_match_type,
                t.accepted_name, t.inat_taxon_id, t.source_section, t.source_page,
                json.dumps(t.model_dump(mode="json"), ensure_ascii=False),
            )
            for t in local_taxa()
        ],
    )
    connection.executemany(
        "INSERT INTO local_measurements VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?, ?, ?, ?)",
        [
            (
                m.measurement_id, m.dataset_id, m.event_date, m.island_id, m.location_id,
                m.location_label, m.scientific_name, m.gbif_usage_key, m.measurement_type,
                m.measurement_value, m.value_min, m.value_max, m.value_qualifier,
                m.measurement_unit, m.taxonomic_group, int(m.is_total), m.measurement_remarks,
                m.source_section, m.license,
                json.dumps(m.model_dump(mode="json"), ensure_ascii=False),
            )
            for m in local_measurements()
        ],
    )
    connection.commit()

    return {
        table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("islands", "sources", "sites", "local_datasets", "local_taxa",
                      "local_measurements", "beach_sources")
    }


_ISLAND_BY_NAME = {island.name: island.id for island in ISLANDS}


def _island_id(name: str | None) -> str | None:
    """Island names arrive spelled as each source spells them; ids are the join key."""
    return _ISLAND_BY_NAME.get(name) if name else None


def _as_bool(value) -> int | None:
    return None if value is None else int(bool(value))


def _verify(connection: sqlite3.Connection) -> list[str]:
    """Checks that would catch a silently wrong build."""
    problems = []
    checks = [
        ("islands", 10, "SELECT count(*) FROM islands"),
        ("protected areas", 47, "SELECT count(*) FROM sites WHERE kind='protected_area'"),
    ]
    for label, expected, query in checks:
        actual = connection.execute(query).fetchone()[0]
        if actual != expected:
            problems.append(f"{label}: expected {expected}, got {actual}")

    orphans = connection.execute(
        "SELECT count(*) FROM local_taxa t"
        " LEFT JOIN local_datasets d ON d.dataset_id = t.dataset_id WHERE d.dataset_id IS NULL"
    ).fetchone()[0]
    if orphans:
        problems.append(f"{orphans} taxa reference a dataset that is not in local_datasets")

    bad_islands = connection.execute(
        "SELECT count(*) FROM local_measurements m LEFT JOIN islands i ON i.id = m.island_id"
        " WHERE m.island_id IS NOT NULL AND i.id IS NULL"
    ).fetchone()[0]
    if bad_islands:
        problems.append(f"{bad_islands} measurements reference an unknown island_id")

    if connection.execute("SELECT count(*) FROM local_taxa").fetchone()[0] == 0:
        problems.append("no local taxa — run scripts/build_local_seed.py first")

    return problems


def build(db_path: Path) -> dict[str, int]:
    """Build at a temporary path, verify, then move into place."""
    temporary = db_path.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(temporary)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        counts = _seed(connection)
        problems = _verify(connection)
    finally:
        connection.close()

    if problems:
        temporary.unlink(missing_ok=True)
        for problem in problems:
            print(f"  ! {problem}", file=sys.stderr)
        sys.exit(f"{len(problems)} problems — {db_path} left untouched")

    temporary.replace(db_path)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"output path; defaults to $CVBIO_SQLITE_PATH or {DEFAULT_DB}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="build into a scratch file and verify it, without replacing the real one",
    )
    args = parser.parse_args()

    target = args.db.with_suffix(".check") if args.check else args.db
    counts = build(target)
    for table, count in counts.items():
        print(f"  {count:6d}  {table}")

    if args.check:
        target.unlink(missing_ok=True)
        print(f"ok — {args.db.name} would build cleanly")
    else:
        size = target.stat().st_size / 1024
        print(f"wrote {target} ({size:.0f} KB)")


if __name__ == "__main__":
    main()
