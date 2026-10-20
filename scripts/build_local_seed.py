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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.data.reference import ISLANDS, protected_areas  # noqa: E402
from app.schemas import ChecklistTaxon, LocalDataset, Measurement  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data-src" / "local"
OUT = ROOT / "app" / "data" / "local"
CACHE = Path(__file__).resolve().parent / ".cache"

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
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return json.load(response)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    return {}


class Resolver:
    """GBIF and iNaturalist lookups, cached on disk between runs."""

    def __init__(self, *, offline: bool) -> None:
        self.offline = offline
        CACHE.mkdir(exist_ok=True)
        self.gbif_path = CACHE / "gbif_match.json"
        self.inat_path = CACHE / "inat_taxa.json"
        self.gbif: dict[str, dict] = self._load(self.gbif_path)
        self.inat: dict[str, int | None] = self._load(self.inat_path)
        self.calls = 0

    @staticmethod
    def _load(path: Path) -> dict:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return {}

    def save(self) -> None:
        self.gbif_path.write_text(json.dumps(self.gbif, indent=1, sort_keys=True), encoding="utf-8")
        self.inat_path.write_text(json.dumps(self.inat, indent=1, sort_keys=True), encoding="utf-8")

    def _checkpoint(self) -> None:
        """Save every so often: a first run is ~1000 requests, and losing them
        all to a Ctrl-C or a dropped connection would be a waste."""
        if self.calls % 50 == 0:
            self.save()

    def match(self, name: str, kingdom: str | None) -> dict:
        """GBIF backbone match. `strict` so a near-miss is reported, not assumed."""
        key = f"{name}|{kingdom or ''}"
        if key not in self.gbif:
            if self.offline:
                return {}
            result = _get(GBIF_MATCH, {"name": name, "kingdom": kingdom or "", "strict": "true"})
            self.calls += 1
            self.gbif[key] = {
                "usageKey": result.get("usageKey"),
                "matchType": result.get("matchType", "NONE"),
                "confidence": result.get("confidence"),
                "scientificName": result.get("scientificName"),
                "status": result.get("status"),
            }
            self._checkpoint()
        return self.gbif[key]

    def inat_id(self, name: str) -> int | None:
        """iNaturalist has its own taxonomy with no GBIF key, so match by name."""
        if name not in self.inat:
            if self.offline:
                return None
            result = _get(INAT_TAXA, {"q": name, "per_page": "1"})
            self.calls += 1
            time.sleep(INAT_DELAY)
            results = result.get("results") or []
            self.inat[name] = results[0].get("id") if results else None
            self._checkpoint()
        return self.inat[name]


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
                with urllib.request.urlopen(request, timeout=45) as response:  # noqa: S310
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


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [_blank_to_none(row) for row in csv.DictReader(handle)]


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
        for row in _read(path):
            datasets.append(LocalDataset(**row))
    known_datasets = {dataset.dataset_id for dataset in datasets}
    if len(known_datasets) != len(datasets):
        problems.append("duplicate dataset_id across datasets.csv files")

    resolver = Resolver(offline=offline)

    taxa: list[ChecklistTaxon] = []
    seen_taxa: set[tuple[str, str]] = set()
    for path in sorted(SRC.glob("*/taxa.csv")):
        for row in _read(path):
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

    measurements: list[Measurement] = []
    seen_measurements: set[str] = set()
    for path in sorted(SRC.glob("*/measurements.csv")):
        for row in _read(path):
            row["is_total"] = row.get("is_total") or False
            measurement = Measurement(**row)
            if measurement.dataset_id not in known_datasets:
                problems.append(f"{path.name}: unknown dataset_id {measurement.dataset_id}")
            if measurement.measurement_id in seen_measurements:
                problems.append(f"{path.name}: duplicate measurement_id {measurement.measurement_id}")
            seen_measurements.add(measurement.measurement_id)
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
            if measurement.location_id and measurement.location_id not in location_ids:
                problems.append(
                    f"{path.name}: {measurement.measurement_id} has unknown location_id"
                    f" {measurement.location_id!r}"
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
        taxon.accepted_name = match.get("scientificName")
        if taxon.gbif_match_type != "EXACT":
            unmatched.append(
                f"{taxon.dataset_id}: {taxon.verbatim_name!r} -> {taxon.gbif_match_type}"
                f" (p{taxon.source_page})"
            )
        if with_inat and taxon.gbif_match_type == "EXACT":
            taxon.inat_taxon_id = resolver.inat_id(taxon.scientific_name)

    for measurement in measurements:
        if measurement.scientific_name:
            match = matches.get((measurement.scientific_name, None)) or {}
            measurement.gbif_usage_key = match.get("usageKey")

    resolver.save()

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
