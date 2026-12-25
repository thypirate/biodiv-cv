from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app import database, monitoring
from app.cache import cache_stats
from app.clients import optional
from app.config import settings
from app.links import place_species_links
from app.rate_limiter import limiter
from app.schemas import (
    Island,
    IslandSpecies,
    PlaceSpecies,
    SourceCitation,
    SourceCoverage,
    SourceDetail,
    SourceInfo,
)
from app.sources import gbif, protectedplanet

router = APIRouter(tags=["meta"])

# One island species request fans out to GBIF species details. Bound the calls
# in flight so a full page does not send them all at once.
_ISLAND_SPECIES_CONCURRENCY = 8


@router.get("/health", summary="Liveness probe")
@limiter.exempt
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": settings.version,
        "api_version": settings.api_version,
        "cache": cache_stats(),
        "monitoring": monitoring.monitoring_stats(),
    }


@router.get("/v1/islands", response_model=list[Island], summary="The islands of Cape Verde")
@limiter.limit("120/minute")
async def islands(request: Request) -> list[Island]:
    rows = await database.islands(request.app.state.database)
    return [Island.model_validate(row) for row in rows]

@router.get("/v1/islands/{island_id}", response_model=Island, summary="A single island of Cape Verde")
@limiter.limit("120/minute")
async def island(request: Request, island_id: str) -> Island:
    row = await database.island(request.app.state.database, island_id)
    if row:
        return Island.model_validate(row)
    raise HTTPException(status_code=404, detail="Island not found")


async def _gbif_species_details(rows: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    semaphore = asyncio.Semaphore(_ISLAND_SPECIES_CONCURRENCY)

    async def detail(key: int) -> dict[str, Any] | None:
        async with semaphore:
            return await optional(gbif.species_detail(key))

    return await asyncio.gather(*(detail(row["key"]) for row in rows))


@router.get(
    "/v1/islands/{island_id}/species",
    response_model=IslandSpecies,
    summary="Species recorded on one island",
    description=(
        "Merges bundled local records that name the island with up to `limit` "
        "top GBIF species for it. `total` counts the returned items only, and "
        "`gbif_capped` is true when GBIF hit that limit and may have more. "
        "Island membership uses each source's own island field, not a "
        "bounding box."
    ),
)
@limiter.limit("20/minute")
async def island_species(
    request: Request,
    island_id: str,
    limit: int = Query(
        20, ge=1, le=50, description="Maximum number of top GBIF species to include"
    ),
) -> IslandSpecies:
    connection = request.app.state.database
    row = await database.island(connection, island_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Island not found")
    island = Island.model_validate(row)

    local_measurements, local_checklist, gbif_rows = await asyncio.gather(
        database.place_species(connection, island_id=island_id),
        database.island_checklist_species(connection, island_id),
        optional(gbif.top_species(limit, island=island.name)),
    )

    merged: dict[str, PlaceSpecies] = {}
    sources: set[str] = set()
    for item in [*local_checklist, *local_measurements]:
        name_key = item["scientific_name"].casefold()
        sources.update(item["datasets"])
        existing = merged.get(name_key)
        if existing is None:
            merged[name_key] = PlaceSpecies(
                gbif_key=item["gbif_usage_key"],
                scientific_name=item["scientific_name"],
                measurement_count=item["measurement_count"],
                datasets=list(item["datasets"]),
            )
        else:
            existing.measurement_count += item["measurement_count"]
            existing.datasets = sorted(set(existing.datasets) | set(item["datasets"]))
            existing.gbif_key = existing.gbif_key or item["gbif_usage_key"]

    unavailable: list[str] = []
    if gbif_rows is None:
        unavailable.append("gbif")
    else:
        sources.add("gbif")
        details = await _gbif_species_details(gbif_rows)
        for gbif_row, detail in zip(gbif_rows, details, strict=True):
            if detail is None:
                continue
            species = gbif.to_species(detail)
            match = next(
                (item for item in merged.values() if item.gbif_key == gbif_row["key"]),
                None,
            )
            if match is None:
                for name in (species.scientific_name, species.canonical_name):
                    if name and name.casefold() in merged:
                        match = merged[name.casefold()]
                        break
            if match is None:
                match = PlaceSpecies(
                    gbif_key=gbif_row["key"],
                    scientific_name=species.scientific_name,
                    canonical_name=species.canonical_name,
                )
                merged[species.scientific_name.casefold()] = match
            match.gbif_key = match.gbif_key or gbif_row["key"]
            match.canonical_name = match.canonical_name or species.canonical_name
            match.occurrence_count = gbif_row["count"]

    ordered = sorted(
        merged.values(),
        key=lambda item: (
            -(item.occurrence_count or 0),
            -item.measurement_count,
            item.scientific_name.casefold(),
        ),
    )
    results = [
        item.model_copy(
            update={
                "links": place_species_links(
                    item, island_id=island_id, island_name=island.name
                )
            }
        )
        for item in ordered
    ]
    return IslandSpecies(
        island=island,
        total=len(results),
        gbif_limit=limit,
        gbif_capped=gbif_rows is not None and len(gbif_rows) >= limit,
        results=results,
        sources=sorted(sources),
        unavailable_sources=unavailable,
    )


@router.get(
    "/v1/islands/{island_id}/stats",
    summary="Indicators for one island",
    description=(
        "Counts from bundled local data and protected areas, plus GBIF "
        "occurrence records assigned to the island. GBIF is left out with a "
        "note when it is unavailable."
    ),
)
@limiter.limit("20/minute")
async def island_stats(request: Request, island_id: str) -> dict[str, Any]:
    connection = request.app.state.database
    row = await database.island(connection, island_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Island not found")
    island = Island.model_validate(row)

    gbif_total, measurements, species_rows, checklist_rows, areas, all_beaches = (
        await asyncio.gather(
            optional(gbif.occurrence_count(island=island.name)),
            database.measurement_page(
                connection,
                island=island_id,
                species=None,
                type_=None,
                year=None,
                dataset=None,
                include_totals=False,
                limit=1,
                offset=0,
            ),
            database.place_species(connection, island_id=island_id),
            database.island_checklist_species(connection, island_id),
            database.protected_areas(connection),
            database.beaches(connection),
        )
    )
    measurement_total, _rows, measurement_sources = measurements
    island_areas = [area for area in areas if area.get("island") == island.name]
    island_beaches = [
        beach
        for beach in all_beaches
        if (beach.get("island") or {}).get("href") == f"/v1/islands/{island_id}"
    ]
    local_species = {item["scientific_name"].casefold() for item in species_rows}
    local_species.update(item["scientific_name"].casefold() for item in checklist_rows)
    sources = ["ingt", *sorted(set(measurement_sources))]
    if gbif_total is not None:
        sources.insert(0, "gbif")
    return {
        "island": island.model_dump(),
        "gbif_occurrences": gbif_total,
        "local_species": len(local_species),
        "local_measurements": measurement_total,
        "protected_areas": len(island_areas),
        "protected_area_km2": round(
            sum(area.get("reported_area_km2") or 0 for area in island_areas), 1
        ),
        "beaches": len(island_beaches),
        "sources": sources,
        "unavailable_sources": [] if gbif_total is not None else ["gbif"],
    }

@router.get("/v1/sources", response_model=list[SourceInfo], summary="Upstream data sources and licences")
@limiter.limit("120/minute")
async def sources(request: Request) -> list[SourceInfo]:
    return [
        SourceInfo(**source.model_dump())
        for source in await _source_details(request)
    ]


@router.get(
    "/v1/sources/{source_id}",
    response_model=SourceDetail,
    summary="Full provenance record for one source",
)
@limiter.limit("120/minute")
async def source(request: Request, source_id: str) -> SourceDetail:
    return await _find_source(request, source_id)


@router.get(
    "/v1/sources/{source_id}/citation",
    response_model=SourceCitation,
    summary="Citation for one source",
)
@limiter.limit("120/minute")
async def source_citation(request: Request, source_id: str) -> SourceCitation:
    item = await _find_source(request, source_id)
    return SourceCitation(key=item.key, citation=item.citation)


@router.get(
    "/v1/sources/{source_id}/coverage",
    response_model=SourceCoverage,
    summary="Time range covered by one source",
)
@limiter.limit("120/minute")
async def source_coverage(request: Request, source_id: str) -> SourceCoverage:
    item = await _find_source(request, source_id)
    return SourceCoverage(key=item.key, temporal_coverage=item.temporal_coverage)


def _upstream_sources() -> list[SourceDetail]:
    return [
        SourceDetail(
            key="gbif",
            name="Global Biodiversity Information Facility",
            url="https://www.gbif.org",
            license="Per-dataset (CC0 / CC BY / CC BY-NC)",
            publisher="Global Biodiversity Information Facility",
            used_for=["occurrences", "species", "taxonomy", "conservation status"],
        ),
        SourceDetail(
            key="inaturalist",
            name="iNaturalist",
            url="https://www.inaturalist.org",
            license="Per-observation (CC0 / CC BY / CC BY-NC)",
            publisher="iNaturalist",
            used_for=["community observations", "common names", "photos"],
        ),
        SourceDetail(
            key="wikipedia",
            name="Wikipedia REST API",
            url="https://en.wikipedia.org",
            license="CC BY-SA 4.0",
            publisher="Wikimedia Foundation",
            used_for=["species descriptions"],
        ),
        SourceDetail(
            key="ingt",
            name="Instituto Nacional de Gestão do Território — Rede de Áreas Protegidas de Cabo Verde",
            url="https://metadados-ingt.gov.cv/geonetwork/srv/api/records/09bc0aac-3569-4095-85fe-e2516c2e00a4",
            # The INGT metadata record (published 2023-06-12, updated 2024-06-10)
            # links CC BY 4.0 as the licence governing reuse; its "Copyright"
            # line is an access constraint, not the licence.
            license="CC-BY-4.0",
            publisher="Instituto Nacional de Gestão do Território (INGT)",
            used_for=["protected areas"],
        ),
        SourceDetail(
            key="obis",
            name="Ocean Biodiversity Information System (OBIS)",
            url="https://obis.org",
            license="Per-dataset (CC0 / CC BY / CC BY-NC)",
            publisher="Ocean Biodiversity Information System (OBIS), UNESCO-IOC",
            citation=(
                "OBIS (2026) Ocean Biodiversity Information System. "
                "Intergovernmental Oceanographic Commission of UNESCO. https://obis.org"
            ),
            notes=(
                "Marine records in OBIS area 36 (Cape Verde). Many OBIS records "
                "are also published to GBIF, so OBIS counts stay in their own field "
                "and are never added to GBIF totals."
            ),
            used_for=["marine occurrences", "marine record counts"],
        ),
        SourceDetail(
            key="worms",
            name="World Register of Marine Species (WoRMS)",
            url="https://www.marinespecies.org",
            license="CC BY 4.0",
            publisher="WoRMS Editorial Board (VLIZ)",
            citation=(
                "WoRMS Editorial Board (2026). World Register of Marine Species. "
                "Available from https://www.marinespecies.org at VLIZ. doi:10.14284/170"
            ),
            notes=(
                "Name checks for marine taxa, with AphiaID and accepted name. "
                "It does not replace the GBIF backbone match."
            ),
            used_for=["marine name checks", "taxonomy"],
        ),
        SourceDetail(
            key="protected-planet",
            name="Protected Planet (WDPA)",
            url="https://www.protectedplanet.net",
            license="WDPA Terms of Use (non-commercial)",
            publisher="UNEP-WCMC and IUCN",
            requires_token=True,
            enabled=protectedplanet.enabled(),
            used_for=["protected areas (overrides INGT when enabled)"],
        ),
    ]


async def _source_details(request: Request) -> list[SourceDetail]:
    """Every source: the upstream APIs and the bundled local datasets.

    Local datasets are documents held outside GBIF/iNaturalist/IUCN — a legal
    species list, national statistics, NGO monitoring reports — read from
    `app/data/local` rather than fetched. `used_for` says which endpoint serves
    each one and how many rows it contributes.
    """
    connection = request.app.state.database
    datasets = await database.local_datasets(connection)
    taxa_counts, measurement_counts = await database.local_source_counts(connection)
    return [
        *_upstream_sources(),
        *(
            _local_source(dataset, taxa_counts, measurement_counts)
            for dataset in datasets
        ),
    ]


def _local_source(
    dataset: dict[str, Any],
    taxa_counts: dict[str, int],
    measurement_counts: dict[str, int],
) -> SourceDetail:
    used_for = []
    dataset_id = dataset["dataset_id"]
    if taxa_counts.get(dataset_id):
        used_for.append(f"/v1/checklist ({taxa_counts[dataset_id]} taxa)")
    if measurement_counts.get(dataset_id):
        used_for.append(
            f"/v1/measurements ({measurement_counts[dataset_id]} measurements)"
        )
    return SourceDetail(
        key=dataset_id,
        name=dataset["title"],
        url=dataset["url"] or "",
        license=dataset["license"],
        publisher=dataset.get("publisher"),
        citation=dataset.get("citation"),
        temporal_coverage=dataset.get("temporal_coverage"),
        notes=dataset.get("notes"),
        type=dataset.get("type"),
        access=dataset.get("access"),
        retrieved_at=dataset.get("retrieved_at"),
        contact=dataset.get("contact"),
        version=dataset.get("version"),
        changelog=dataset.get("changelog"),
        used_for=used_for or ["local reference data"],
    )


async def _find_source(request: Request, source_id: str) -> SourceDetail:
    for source in _upstream_sources():
        if source.key == source_id:
            return source
    connection = request.app.state.database
    dataset = await database.local_dataset(connection, source_id)
    if not dataset:
        raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
    taxa_counts, measurement_counts = await database.local_source_counts(connection, source_id)
    return _local_source(dataset, taxa_counts, measurement_counts)
