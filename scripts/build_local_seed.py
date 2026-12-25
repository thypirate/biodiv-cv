#!/usr/bin/env python3
"""Build app/data/local/*.json from the hand-reviewable CSVs in data-src/local.

The CSVs are the source of truth: one directory per dataset, each with a
`datasets.csv` describing its provenance and any of `taxa.csv` (checklists and
legal lists) or `measurements.csv` (aggregates from reports). This script
validates them against the pydantic models in app/schemas.py, resolves GBIF
backbone keys — and optionally iNaturalist taxon ids — and writes the three
seed files the API reads.

Resolution happens *here*, at build time, so a request never depends on GBIF
being up: that is what keeps the local data working when an upstream is down.
Results are cached in scripts/.cache/, so a rebuild costs no network calls.

Validation is strict on the things that quietly corrupt a dataset:

  * every `measurement_type` must be listed in data-src/local/measurement_types.txt
  * every `island_id` must exist in app/data/reference.py
  * every `location_id` must exist in the bundled beaches or protected areas
  * every row must reference a `dataset_id` that has a datasets.csv entry
  * `measurement_id` and the (dataset, verbatim name) pair must be unique
  * a dataset in this public directory must have `access=public` and a citation
  * every dataset needs a version (`x.y.z`) and a `CHANGELOG.md` beside its
    `datasets.csv` whose first `## <version>` entry is that same version
  * every CSV column must be an approved schema field — no stray coordinate,
    location or personal columns are silently ignored

Any of those fails the build. Name resolution does not: a name GBIF cannot match
is written with `gbif_match_type: NONE` and listed in the report, because the
verbatim name is still worth serving. Nothing is ever overwritten by a resolved
value — `scientific_name` and `accepted_name` sit side by side.

Usage:
  uv run scripts/build_local_seed.py              # build, resolving GBIF keys
  uv run scripts/build_local_seed.py --offline    # no network, cache only
  uv run scripts/build_local_seed.py --inat       # also resolve iNaturalist ids
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.data.reference import ISLANDS, protected_areas
from app.schemas import ChecklistTaxon, LocalDataset, Measurement

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data-src" / "local"
OUT = ROOT / "app" / "data" / "local"

# Columns allowed in each CSV. The two *_label columns are legacy labels the
# loader drops; everything else must be a field of the schema model.
APPROVED_FIELDS = {
    "dataset": set(LocalDataset.model_fields),
    "taxon": set(ChecklistTaxon.model_fields) | {"establishment_means_label", "endemism_label"},
    "measurement": set(Measurement.model_fields),
}

# National categories that mark a species as sensitive for location sharing.
SENSITIVE_STATUSES = {"CR", "EN", "VU", "R"}

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
CHANGELOG_HEADING = re.compile(r"^##\s+(\d+\.\d+\.\d+)\b", re.MULTILINE)

GBIF_MATCH = "https://api.gbif.org/v1/species/match"
INAT_TAXA = "https://api.inaturalist.org/v1/taxa"
USER_AGENT = "cv-biodiv-open-data-api build-local-seed (+https://github.com/thypirate/biodiv-cv)"
# iNaturalist asks clients to stay at roughly one request a second.
INAT_DELAY = 1.1


def _get(url: str, params: dict[str, str]) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": USER_AGENT})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    return {}


class Resolver:
    """Name resolutions, held in a **committed** CSV rather than a local cache.

    `data-src/local/gbif_matches.csv` is part of the repository because it is a
    build *input*, not a by-product: without it an offline build has no keys to
    give, and it used to produce a seed with every `gbif_usage_key` silently
    missing — 975 species links quietly turned into none, exit code 0. A
    contributor fixing one typo in a CSV would have shipped that.

    So resolutions live beside the data they resolve, are reviewable in a diff,
    and make `--offline` produce byte-identical output to an online run. Only a
    name that is *new* needs the network, and then only once, after which it is
    committed too.
    """

    FIELDS: ClassVar[list[str]] = [
        "scientific_name",
        "kingdom",
        "gbif_usage_key",
        "gbif_match_type",
        "gbif_confidence",
        "accepted_name",
        "inat_taxon_id",
        "resolved_at",
    ]

    def __init__(self, *, offline: bool) -> None:
        self.offline = offline
        self.path = SRC / "gbif_matches.csv"
        self.rows: dict[tuple[str, str], dict] = {}
        self.calls = 0
        self.added = 0

        if self.path.exists():
            with self.path.open(encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    self.rows[(row["scientific_name"], row["kingdom"])] = row

    @property
    def resolved(self) -> int:
        return sum(1 for row in self.rows.values() if row.get("gbif_usage_key"))

    def save(self) -> None:
        ordered = sorted(self.rows.values(), key=lambda row: (row["kingdom"], row["scientific_name"]))
        with self.path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.FIELDS)
            writer.writeheader()
            writer.writerows({field: row.get(field, "") for field in self.FIELDS} for row in ordered)

    def match(self, name: str, kingdom: str | None) -> dict:
        """GBIF backbone match. `strict`, so a near-miss is reported, not assumed."""
        key = (name, kingdom or "")
        row = self.rows.get(key)
        if row is None:
            if self.offline:
                return {}
            result = _get(GBIF_MATCH, {"name": name, "kingdom": kingdom or "", "strict": "true"})
            self.calls += 1
            self.added += 1
            row = self.rows[key] = {
                "scientific_name": name,
                "kingdom": kingdom or "",
                "gbif_usage_key": result.get("usageKey") or "",
                "gbif_match_type": result.get("matchType") or "NONE",
                "gbif_confidence": result.get("confidence") or "",
                "accepted_name": result.get("scientificName") or "",
                "inat_taxon_id": "",
                "resolved_at": datetime.now(UTC).date().isoformat(),
            }
            if self.calls % 50 == 0:
                self.save()  # a first run is ~1000 requests; do not lose them to a Ctrl-C

        confidence = row.get("gbif_confidence")
        return {
            "usageKey": int(row["gbif_usage_key"]) if row.get("gbif_usage_key") else None,
            "matchType": row.get("gbif_match_type") or "NONE",
            "confidence": int(confidence) if confidence else None,
            "scientificName": row.get("accepted_name") or None,
        }

    def inat_id(self, name: str, kingdom: str | None) -> int | None:
        """iNaturalist has its own taxonomy with no GBIF key, so match by name."""
        key = (name, kingdom or "")
        row = self.rows.get(key)
        if row is None:
            return None
        if row.get("inat_taxon_id"):
            return int(row["inat_taxon_id"])
        if self.offline or row.get("inat_taxon_id") == "none":
            return None

        result = _get(INAT_TAXA, {"q": name, "per_page": "1"})
        self.calls += 1
        time.sleep(INAT_DELAY)
        results = result.get("results") or []
        row["inat_taxon_id"] = str(results[0]["id"]) if results else "none"
        return int(row["inat_taxon_id"]) if results else None


def check_links(datasets) -> list[str]:
    """Fetch every dataset URL and report the ones that no longer resolve.

    Local data is only worth serving while a reader can reach the document it
    came from: a figure nobody can check is not evidence. So a source whose link
    is broken is not ingested, and this re-checks the ones already in the seed.
    HEAD first, then GET, because some repositories answer HEAD with metadata
    about the file rather than the file.
    """
    failures = []
    for dataset in datasets:
        if not dataset.url:
            failures.append(f"{dataset.dataset_id}: no url recorded")
            continue
        status = None
        for method in ("HEAD", "GET"):
            request = urllib.request.Request(
                dataset.url, method=method, headers={"User-Agent": USER_AGENT}
            )
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    status = response.status
                break
            except urllib.error.HTTPError as error:
                status = error.code
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                status = f"{type(error).__name__}: {error}"
        if status != 200:
            failures.append(f"{dataset.dataset_id}: {dataset.url} -> {status}")
        print(f"  {'ok  ' if status == 200 else 'FAIL'}  {dataset.dataset_id}")
    return failures


def _blank_to_none(row: dict[str, str]) -> dict:
    return {key: (value if value != "" else None) for key, value in row.items()}


def _read(path: Path, kind: str, problems: list[str]) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for column in reader.fieldnames or []:
            if column not in APPROVED_FIELDS[kind]:
                problems.append(
                    f"{path.name}: column {column!r} is not an approved {kind} field"
                )
        return [_blank_to_none(row) for row in reader]


def _read_changelog(
    source_dir: Path, dataset_id: str, version: str, problems: list[str]
) -> str | None:
    """Read one dataset's CHANGELOG.md and check its newest entry matches version."""
    path = source_dir / "CHANGELOG.md"
    if not path.is_file():
        problems.append(f"{dataset_id}: missing CHANGELOG.md beside datasets.csv")
        return None
    text = path.read_text(encoding="utf-8").strip()
    versions = CHANGELOG_HEADING.findall(text)
    if not versions:
        problems.append(f"{dataset_id}: CHANGELOG.md has no '## <version>' entry")
        return text
    if versions[0] != version:
        problems.append(
            f"{dataset_id}: datasets.csv version {version} is not the newest "
            f"CHANGELOG.md entry ({versions[0]})"
        )
    return text


def _measurement_types() -> set[str]:
    lines = (SRC / "measurement_types.txt").read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def _location_ids() -> set[str]:
    beaches = json.loads((ROOT / "app" / "data" / "beaches.json").read_text(encoding="utf-8"))
    return {row["id"] for row in beaches} | {area.id for area in protected_areas()}


def build(*, offline: bool, with_inat: bool) -> tuple[list, list, list, list[str]]:
    island_ids = {island.id for island in ISLANDS}
    location_ids = _location_ids()
    known_types = _measurement_types()
    problems: list[str] = []
    duplicates: list[str] = []
    report: list[str] = []

    datasets: list[LocalDataset] = []
    for path in sorted(SRC.glob("*/datasets.csv")):
        for row in _read(path, "dataset", problems):
            dataset = LocalDataset(**row)
            if not dataset.version or not VERSION_RE.match(dataset.version):
                problems.append(
                    f"{dataset.dataset_id}: version must look like 1.0.0, "
                    f"got {dataset.version!r}"
                )
            else:
                dataset.changelog = _read_changelog(
                    path.parent, dataset.dataset_id, dataset.version, problems
                )
            datasets.append(dataset)
    known_datasets = {dataset.dataset_id for dataset in datasets}
    if len(known_datasets) != len(datasets):
        problems.append("duplicate dataset_id across datasets.csv files")
    for dataset in datasets:
        if dataset.access != "public":
            problems.append(
                f"{dataset.dataset_id}: access is {dataset.access!r}, not 'public' — "
                "data-src/local is a public directory, so restricted raw data must "
                "stay out of git history; only an approved aggregated view marked "
                "public may be added as its own dataset"
            )
        if not dataset.citation:
            problems.append(f"{dataset.dataset_id}: a public dataset needs a citation")

    resolver = Resolver(offline=offline)

    taxa: list[ChecklistTaxon] = []
    seen_taxa: set[tuple[str, str]] = set()
    for path in sorted(SRC.glob("*/taxa.csv")):
        for row in _read(path, "taxon", problems):
            row["islands"] = (row.get("islands") or "").split(";") if row.get("islands") else []
            row.pop("establishment_means_label", None)
            row.pop("endemism_label", None)
            taxon = ChecklistTaxon(**row)
            if taxon.dataset_id not in known_datasets:
                problems.append(f"{path.name}: unknown dataset_id {taxon.dataset_id}")
            key = (taxon.dataset_id, taxon.verbatim_name)
            if key in seen_taxa:
                # Not fatal: a legal list can print the same species twice, as
                # Decreto-Lei 8/2022 does for Pseudocyphellaria aurata across a
                # page break. Both rows are kept, each with its own page.
                duplicates.append(
                    f"{taxon.dataset_id}: {taxon.verbatim_name!r} listed again on p{taxon.source_page}"
                )
            seen_taxa.add(key)
            for island in taxon.islands:
                if island not in island_ids:
                    problems.append(f"{path.name}: unknown island_id {island!r}")
            taxa.append(taxon)

    sensitive_species = {
        taxon.scientific_name
        for taxon in taxa
        if (taxon.national_status or "").upper() in SENSITIVE_STATUSES
    }

    measurements: list[Measurement] = []
    seen_measurements: set[str] = set()
    series_signatures: dict[str, tuple] = {}
    for path in sorted(SRC.glob("*/measurements.csv")):
        for row in _read(path, "measurement", problems):
            row["is_total"] = row.get("is_total") or False
            measurement = Measurement(**row)
            if measurement.dataset_id not in known_datasets:
                problems.append(f"{path.name}: unknown dataset_id {measurement.dataset_id}")
            if measurement.measurement_id in seen_measurements:
                problems.append(f"{path.name}: duplicate measurement_id {measurement.measurement_id}")
            seen_measurements.add(measurement.measurement_id)
            if measurement.series_id:
                signature = (
                    measurement.spatial_scope,
                    measurement.survey_method,
                    measurement.scientific_name,
                    measurement.measurement_type,
                    measurement.measurement_unit,
                )
                previous = series_signatures.setdefault(measurement.series_id, signature)
                if previous != signature:
                    problems.append(
                        f"{path.name}: {measurement.measurement_id} reuses series_id "
                        f"{measurement.series_id!r} with a different scope, method, "
                        "species, type or unit"
                    )
            if not measurement.event_date:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has no period"
                )
            if (
                measurement.measurement_value is None
                and measurement.value_min is None
                and measurement.value_max is None
            ):
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has no value or range"
                )
            if measurement.measurement_type not in known_types:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} uses measurement_type"
                    f" {measurement.measurement_type!r}, which is not in measurement_types.txt"
                )
            if measurement.island_id and measurement.island_id not in island_ids:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has unknown island_id"
                    f" {measurement.island_id!r}"
                )
            if measurement.spatial_scope == "national" and measurement.island_id:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} is a national figure "
                    f"but has island_id {measurement.island_id!r}"
                )
            country_label = next(
                (
                    value
                    for value in (measurement.coverage, measurement.location_label)
                    if (value or "").strip().casefold() == "cabo verde"
                ),
                None,
            )
            if measurement.spatial_scope != "national" and country_label:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has country coverage "
                    f"{country_label!r} for spatial_scope {measurement.spatial_scope!r}; "
                    "a country-level figure must use spatial_scope 'national'"
                )
            if measurement.location_id and measurement.location_id not in location_ids:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has unknown location_id"
                    f" {measurement.location_id!r}"
                )
            if (
                measurement.location_id
                and measurement.location_id.startswith("beach-")
                and measurement.scientific_name in sensitive_species
            ):
                problems.append(
                    f"{path.name}: {measurement.measurement_id} uses beach location "
                    f"{measurement.location_id} for sensitive species "
                    f"{measurement.scientific_name}; use an island or a protected area"
                )
            measurements.append(measurement)

    if problems:
        for problem in problems:
            print(f"  ! {problem}", file=sys.stderr)
        sys.exit(f"{len(problems)} problems in data-src/local — nothing written")

    # Resolve names only once per (name, kingdom), then share the result.
    names = {(taxon.scientific_name, taxon.kingdom) for taxon in taxa}
    names |= {
        (measurement.scientific_name, None)
        for measurement in measurements
        if measurement.scientific_name
    }
    print(f"resolving {len(names)} distinct names against GBIF"
          f"{' (cache only)' if offline else ''}")
    matches = {pair: resolver.match(pair[0], pair[1]) for pair in sorted(names, key=str)}

    unmatched: list[str] = []
    for taxon in taxa:
        match = matches.get((taxon.scientific_name, taxon.kingdom)) or {}
        taxon.gbif_usage_key = match.get("usageKey")
        taxon.gbif_match_type = match.get("matchType") or "NONE"
        taxon.gbif_confidence = match.get("confidence")
        taxon.accepted_name = match.get("scientificName")
        if taxon.gbif_match_type != "EXACT":
            unmatched.append(
                f"{taxon.dataset_id}: {taxon.verbatim_name!r} -> {taxon.gbif_match_type}"
                f" (p{taxon.source_page})"
            )
        if with_inat and taxon.gbif_match_type == "EXACT":
            taxon.inat_taxon_id = resolver.inat_id(taxon.scientific_name, taxon.kingdom)

    for measurement in measurements:
        if measurement.scientific_name:
            match = matches.get((measurement.scientific_name, None)) or {}
            measurement.gbif_usage_key = match.get("usageKey")

    resolver.save()

    keyed = sum(1 for taxon in taxa if taxon.gbif_usage_key)
    if keyed < resolver.resolved:
        problems.append(
            f"the seed would carry {keyed} GBIF keys but data-src/local/gbif_matches.csv "
            f"holds {resolver.resolved} — resolutions were lost, not gained"
        )
    unresolved = sorted(
        {(taxon.scientific_name, taxon.kingdom or "") for taxon in taxa if not taxon.gbif_usage_key}
        - {key for key, row in resolver.rows.items() if not row.get("gbif_usage_key")}
    )
    if unresolved:
        problems.append(
            f"{len(unresolved)} names are not in gbif_matches.csv"
            + (" — rerun without --offline to resolve and commit them" if offline else "")
        )
    if problems:
        for problem in problems:
            print(f"  ! {problem}", file=sys.stderr)
        sys.exit(f"{len(problems)} problems — nothing written")

    exact = sum(1 for taxon in taxa if taxon.gbif_match_type == "EXACT")
    report.append(f"{len(datasets)} datasets, {len(taxa)} taxa, {len(measurements)} measurements")
    if taxa:
        report.append(f"GBIF: {exact}/{len(taxa)} exact matches ({exact / len(taxa):.0%})")
    report.append(f"{resolver.calls} API calls this run")
    if duplicates:
        report.append("")
        report.append("names the source lists more than once (kept as printed):")
        report.extend(f"  {line}" for line in duplicates)

    return datasets, taxa, measurements, report + ["", "names needing review:", *unmatched]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the local-data seed")
    parser.add_argument("--offline", action="store_true", help="use the cache, make no requests")
    parser.add_argument("--inat", action="store_true", help="also resolve iNaturalist taxon ids")
    parser.add_argument("--report", type=Path, help="write the review report here")
    parser.add_argument(
        "--check-links",
        action="store_true",
        help="fetch every dataset url and fail if one no longer resolves",
    )
    args = parser.parse_args()

    datasets, taxa, measurements, report = build(offline=args.offline, with_inat=args.inat)

    if args.check_links:
        print(f"checking {len(datasets)} source links")
        broken = check_links(datasets)
        if broken:
            for failure in broken:
                print(f"  ! {failure}", file=sys.stderr)
            sys.exit(f"{len(broken)} source links are broken — nothing written")

    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("datasets", datasets),
        ("taxa", taxa),
        ("measurements", measurements),
    ):
        payload = [
            row.model_dump(mode="json", exclude_none=True, exclude={"links"})
            for row in rows
        ]
        (OUT / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(f"wrote {len(payload):5d} rows to app/data/local/{name}.json")

    text = "\n".join(report)
    if args.report:
        args.report.write_text(text + "\n", encoding="utf-8")
        print(f"review report: {args.report}")
    else:
        print(text[: text.find("names needing review:") + 21])
        print(f"  ({len(report) - report.index('names needing review:') - 1} names listed;"
              f" pass --report PATH to write them out)")


if __name__ == "__main__":
    main()
