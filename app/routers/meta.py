from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app import database
from app.cache import cache_stats
from app.config import settings
from app.rate_limiter import limiter
from app.schemas import (
    Island,
    SourceCitation,
    SourceCoverage,
    SourceDetail,
    SourceInfo,
)
from app.sources import protectedplanet

router = APIRouter(tags=["meta"])


@router.get("/health", summary="Liveness probe")
@limiter.exempt
async def health() -> dict[str, Any]:
    return {"status": "ok", "version": settings.version, "cache": cache_stats()}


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
