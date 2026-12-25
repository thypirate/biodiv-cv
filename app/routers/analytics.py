from __future__ import annotations

import re
import unicodedata
from typing import Any

from fastapi import APIRouter, Query, Request

from app import database
from app.rate_limiter import limiter
from app.schemas import (
    ConservationCategory,
    ConservationIndicator,
    ConservationReport,
    EndemismReport,
    IslandEndemism,
    IslandRichness,
    NationalEndemism,
    SeasonalityReport,
    SeasonRange,
    SpeciesRichnessReport,
    TimeSeries,
    TimeSeriesPoint,
    TimeSeriesResponse,
)

router = APIRouter(prefix="/v1/analytics", tags=["analytics"])

_SEASON = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?/\d{4}-\d{2}(?:-\d{2})?$")


def _slug(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-") or "-"


def _start_year(period: str | None) -> int | None:
    if period and len(period) >= 4 and period[:4].isdigit():
        return int(period[:4])
    return None


def _series_key(row: dict[str, Any]) -> str:
    """Stable key for rows with no explicit series_id.

    The fallback keeps different scopes, species, units and taxonomic groups
    apart instead of joining them into one series.
    """
    if row.get("series_id"):
        return str(row["series_id"])
    place = row.get("location_id") or row.get("island_id") or _slug(row.get("location_label"))
    return ":".join(
        [
            row.get("spatial_scope") or "unknown",
            place,
            row.get("measurement_type") or "-",
            _slug(row.get("measurement_unit")),
            _slug(row.get("scientific_name")),
            _slug(row.get("taxonomic_group")),
        ]
    )


def _month_range(start: int, end: int) -> list[int]:
    if end >= start:
        return list(range(start, end + 1))
    return [*range(start, 13), *range(1, end + 1)]


@router.get(
    "/timeseries",
    response_model=TimeSeriesResponse,
    summary="Comparable measurement series over time",
    description=(
        "Groups bundled measurements into series by `series_id` and returns "
        "points ordered by period. Figures with different scopes, units or "
        "series ids are kept in separate series."
    ),
)
@limiter.limit("120/minute")
async def timeseries(
    request: Request,
    island: str | None = Query(None, description="Island id, e.g. boa-vista"),
    species: str | None = Query(None, description="Scientific name, e.g. Caretta caretta"),
    type_: str | None = Query(
        None, alias="type", description="A measurement_type, see /v1/measurements/types"
    ),
    from_year: int | None = Query(
        None, alias="from", ge=1700, le=2100, description="First year, inclusive"
    ),
    to_year: int | None = Query(
        None, alias="to", ge=1700, le=2100, description="Last year, inclusive"
    ),
    include_totals: bool = Query(
        False, description="Include the source's own group totals"
    ),
) -> TimeSeriesResponse:
    connection = request.app.state.database
    rows = await database.all_measurements(connection)

    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("is_total") and not include_totals:
            continue
        if island and row.get("island_id") != island:
            continue
        if species and (row.get("scientific_name") or "").casefold() != species.casefold():
            continue
        if type_ and row.get("measurement_type") != type_:
            continue
        year = _start_year(row.get("event_date"))
        if from_year is not None and (year is None or year < from_year):
            continue
        if to_year is not None and (year is None or year > to_year):
            continue
        groups.setdefault(_series_key(row), []).append(row)

    series: list[TimeSeries] = []
    for key, rows_in_series in groups.items():
        ordered = sorted(
            rows_in_series,
            key=lambda row: (row.get("event_date") or "", row["measurement_id"]),
        )
        first = ordered[0]
        series.append(
            TimeSeries(
                series_id=key,
                dataset_ids=sorted({row["dataset_id"] for row in ordered}),
                island_id=first.get("island_id"),
                location_id=first.get("location_id"),
                location_label=first.get("location_label"),
                species=first.get("scientific_name"),
                measurement_type=first["measurement_type"],
                measurement_unit=first.get("measurement_unit"),
                taxonomic_group=first.get("taxonomic_group"),
                spatial_scope=first.get("spatial_scope"),
                coverage=first.get("coverage"),
                survey_method=first.get("survey_method"),
                points=[
                    TimeSeriesPoint(
                        measurement_id=row["measurement_id"],
                        period=row["event_date"],
                        value=row.get("measurement_value"),
                        value_min=row.get("value_min"),
                        value_max=row.get("value_max"),
                        value_qualifier=row.get("value_qualifier") or "exact",
                        dataset_id=row["dataset_id"],
                        is_total=bool(row.get("is_total")),
                    )
                    for row in ordered
                ],
            )
        )
    series.sort(
        key=lambda item: (
            item.measurement_type,
            item.species or "",
            item.island_id or "",
            item.spatial_scope or "",
            item.series_id,
        )
    )
    sources = sorted({row["dataset_id"] for rows_in_series in groups.values() for row in rows_in_series})
    return TimeSeriesResponse(
        series=series,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


async def _island_indicators(request: Request) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    connection = request.app.state.database
    rows = await database.all_measurements(connection)
    islands = await database.islands(connection)
    return rows, islands


def _island_total_rows(
    rows: list[dict[str, Any]], island_ids: set[str]
) -> list[dict[str, Any]]:
    """Whole-island species indicators only, never a country-level figure.

    A row must name a known island, be classified as whole-island scope, and
    must not carry the country label. This keeps a national total from showing
    up as an island figure even if its scope were mistyped.
    """
    return [
        row
        for row in rows
        if row.get("spatial_scope") == "island_wide"
        and row.get("measurement_type") in {"species_count", "endemic_species_count"}
        and (row.get("taxonomic_group") or "Total") == "Total"
        and row.get("island_id") in island_ids
        and "cabo verde"
        not in {
            (row.get("coverage") or "").strip().casefold(),
            (row.get("location_label") or "").strip().casefold(),
        }
        and row.get("event_date")
    ]


def _island_periods(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    entries: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row["island_id"], row["event_date"])
        entry = entries.setdefault(
            key,
            {
                "species_count": None,
                "endemic_species_count": None,
                "datasets": set(),
            },
        )
        entry[row["measurement_type"]] = row.get("measurement_value")
        entry["datasets"].add(row["dataset_id"])
    return entries


@router.get(
    "/species-richness",
    response_model=SpeciesRichnessReport,
    summary="Species richness by island",
    description=(
        "Species and endemic species totals per island from bundled figures "
        "that state the whole island as their scope."
    ),
)
@limiter.limit("120/minute")
async def species_richness(request: Request) -> SpeciesRichnessReport:
    connection = request.app.state.database
    rows, islands = await _island_indicators(request)
    island_ids = {island["id"] for island in islands}
    entries = {
        key: entry
        for key, entry in _island_periods(_island_total_rows(rows, island_ids)).items()
        if entry["species_count"] is not None
    }
    by_id = {island["id"]: island["name"] for island in islands}
    order = {island["id"]: index for index, island in enumerate(islands)}
    results = [
        IslandRichness(
            island_id=island_id,
            island=by_id.get(island_id, island_id),
            period=period,
            species_count=entry["species_count"],
            endemic_species_count=entry["endemic_species_count"],
            datasets=sorted(entry["datasets"]),
        )
        for (island_id, period), entry in sorted(
            entries.items(), key=lambda item: (order.get(item[0][0], 99), item[0][1])
        )
    ]
    sources = sorted({dataset for entry in entries.values() for dataset in entry["datasets"]})
    return SpeciesRichnessReport(
        results=results,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


@router.get(
    "/endemism",
    response_model=EndemismReport,
    summary="Endemism by island and nationally",
    description=(
        "Endemic species counts and their share of recorded species per island, "
        "plus national figures from the bundled datasets, kept separate by dataset."
    ),
)
@limiter.limit("120/minute")
async def endemism(request: Request) -> EndemismReport:
    connection = request.app.state.database
    rows, islands = await _island_indicators(request)
    island_ids = {island["id"] for island in islands}
    entries = _island_periods(_island_total_rows(rows, island_ids))
    by_id = {island["id"]: island["name"] for island in islands}
    order = {island["id"]: index for index, island in enumerate(islands)}

    results = []
    for (island_id, period), entry in sorted(
        entries.items(), key=lambda item: (order.get(item[0][0], 99), item[0][1])
    ):
        total = entry["species_count"]
        endemic = entry["endemic_species_count"]
        percent = round(endemic / total * 100, 1) if total and endemic is not None else None
        results.append(
            IslandEndemism(
                island_id=island_id,
                island=by_id.get(island_id, island_id),
                period=period,
                species_count=total,
                endemic_species_count=endemic,
                endemic_percent=percent,
                datasets=sorted(entry["datasets"]),
            )
        )

    national: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row.get("spatial_scope") != "national" or row.get("island_id"):
            continue
        if row.get("measurement_type") not in {"species_count", "endemic_species_count"}:
            continue
        if (row.get("taxonomic_group") or "Total") != "Total":
            continue
        if not row.get("event_date"):
            continue
        key = (row["dataset_id"], row["event_date"])
        entry = national.setdefault(
            key, {"species_count": None, "endemic_species_count": None}
        )
        entry[row["measurement_type"]] = row.get("measurement_value")
    national_rows = [
        NationalEndemism(
            dataset_id=dataset_id,
            period=period,
            species_count=entry["species_count"],
            endemic_species_count=entry["endemic_species_count"],
        )
        for (dataset_id, period), entry in sorted(national.items())
    ]
    sources = sorted(
        {dataset for entry in entries.values() for dataset in entry["datasets"]}
        | {dataset_id for dataset_id, _period in national}
    )
    return EndemismReport(
        results=results,
        national=national_rows,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


@router.get(
    "/conservation",
    response_model=ConservationReport,
    summary="National threat categories and conservation indicators",
    description=(
        "Taxa on the national lists grouped by category as printed, plus "
        "bundled proportion and count indicators. The national categories are "
        "kept as printed and are not mapped to IUCN categories."
    ),
)
@limiter.limit("120/minute")
async def conservation(request: Request) -> ConservationReport:
    connection = request.app.state.database
    status_rows = await database.checklist_status_rows(connection)
    counts: dict[str, dict[str, Any]] = {}
    for taxon in status_rows:
        status = taxon["national_status"]
        row = counts.setdefault(
            status, {"status": status, "labels": set(), "count": 0, "endemic": 0}
        )
        row["count"] += 1
        if taxon.get("endemism"):
            row["endemic"] += 1
        if taxon.get("national_status_label"):
            row["labels"].add(taxon["national_status_label"])
    by_status = [
        ConservationCategory(
            status=row["status"],
            labels=sorted(row["labels"]),
            count=row["count"],
            endemic=row["endemic"],
        )
        for row in sorted(counts.values(), key=lambda item: (-item["count"], item["status"]))
    ]

    rows = await database.all_measurements(connection)
    indicators = [
        ConservationIndicator(
            measurement_id=row["measurement_id"],
            dataset_id=row["dataset_id"],
            indicator=row["measurement_type"],
            value=row.get("measurement_value"),
            value_min=row.get("value_min"),
            value_max=row.get("value_max"),
            value_qualifier=row.get("value_qualifier") or "exact",
            unit=row.get("measurement_unit"),
            period=row.get("event_date"),
            coverage=row.get("coverage") or row.get("location_label"),
            spatial_scope=row.get("spatial_scope"),
            taxonomic_group=row.get("taxonomic_group"),
        )
        for row in rows
        if row.get("measurement_type") in {"proportion_threatened", "threatened_species_count"}
    ]
    sources = sorted(
        {taxon["dataset_id"] for taxon in status_rows}
        | {indicator.dataset_id for indicator in indicators}
    )
    return ConservationReport(
        by_status=by_status,
        indicators=indicators,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


@router.get(
    "/seasonality",
    response_model=SeasonalityReport,
    summary="Monitoring seasons from reported date intervals",
    description=(
        "Shows the months each reported season covers, taken from date intervals "
        "such as 2023-06/2023-10. The sources publish no monthly counts, so this "
        "is season coverage, not counts per month."
    ),
)
@limiter.limit("120/minute")
async def seasonality(request: Request) -> SeasonalityReport:
    connection = request.app.state.database
    rows = await database.all_measurements(connection)
    islands = await database.islands(connection)
    island_names = {island["id"]: island["name"] for island in islands}

    seasons: dict[tuple[str | None, str], dict[str, Any]] = {}
    for row in rows:
        period = row.get("event_date") or ""
        if not _SEASON.match(period):
            continue
        key = (row.get("island_id"), period)
        entry = seasons.setdefault(
            key,
            {"species": set(), "measurement_types": set(), "datasets": set()},
        )
        if row.get("scientific_name"):
            entry["species"].add(row["scientific_name"])
        entry["measurement_types"].add(row["measurement_type"])
        entry["datasets"].add(row["dataset_id"])

    results = [
        SeasonRange(
            island_id=island_id,
            island=island_names.get(island_id) if island_id else None,
            period=period,
            start_month=int(period[5:7]),
            end_month=int(period.split("/", 1)[1][5:7]),
            months=_month_range(int(period[5:7]), int(period.split("/", 1)[1][5:7])),
            species=sorted(entry["species"]),
            measurement_types=sorted(entry["measurement_types"]),
            datasets=sorted(entry["datasets"]),
        )
        for (island_id, period), entry in sorted(
            seasons.items(), key=lambda item: (item[0][1], item[0][0] or "")
        )
    ]
    sources = sorted({dataset for entry in seasons.values() for dataset in entry["datasets"]})
    return SeasonalityReport(
        seasons=results,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )
