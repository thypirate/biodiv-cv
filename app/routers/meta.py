from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app import database
from app.cache import cache_stats
from app.config import settings
from app.rate_limiter import limiter
from app.schemas import Island, SourceInfo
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
    local_sources = await _local_sources(request)
    return [
        SourceInfo(
            key="gbif",
            name="Global Biodiversity Information Facility",
            url="https://www.gbif.org",
            license="Per-dataset (CC0 / CC BY / CC BY-NC)",
            used_for=["occurrences", "species", "taxonomy", "conservation status"],
        ),
        SourceInfo(
            key="inaturalist",
            name="iNaturalist",
            url="https://www.inaturalist.org",
            license="Per-observation (CC0 / CC BY / CC BY-NC)",
            used_for=["community observations", "common names", "photos"],
        ),
        SourceInfo(
            key="wikipedia",
            name="Wikipedia REST API",
            url="https://en.wikipedia.org",
            license="CC BY-SA 4.0",
            used_for=["species descriptions"],
        ),
        SourceInfo(
            key="ingt",
            name="Instituto Nacional de Gestão do Território — Rede de Áreas Protegidas de Cabo Verde",
            url="https://metadados-ingt.gov.cv/geonetwork/srv/api/records/09bc0aac-3569-4095-85fe-e2516c2e00a4",
            # The INGT metadata record (published 2023-06-12, updated 2024-06-10)
            # links CC BY 4.0 as the licence governing reuse; its "Copyright"
            # line is an access constraint, not the licence.
            license="CC-BY-4.0",
            used_for=["protected areas"],
        ),
        SourceInfo(
            key="protected-planet",
            name="Protected Planet (WDPA)",
            url="https://www.protectedplanet.net",
            license="WDPA Terms of Use (non-commercial)",
            requires_token=True,
            enabled=protectedplanet.enabled(),
            used_for=["protected areas (overrides INGT when enabled)"],
        ),
        *local_sources,
    ]


async def _local_sources(request: Request) -> list[SourceInfo]:
    """Every local dataset, so provenance stays visible for the bundled seed.

    These are documents and datasets held outside GBIF/iNaturalist/IUCN — a
    legal species list, national statistics, NGO monitoring reports — read from
    `app/data/local` rather than fetched. `used_for` says which endpoint serves
    each one and how many rows it contributes.
    """
    connection = request.app.state.database
    datasets = await database.local_datasets(connection)
    taxa_counts, measurement_counts = await database.local_source_counts(connection)

    sources = []
    for dataset in datasets:
        used_for = []
        dataset_id = dataset["dataset_id"]
        if taxa_counts.get(dataset_id):
            used_for.append(f"/v1/checklist ({taxa_counts[dataset_id]} taxa)")
        if measurement_counts.get(dataset_id):
            used_for.append(
                f"/v1/measurements ({measurement_counts[dataset_id]} measurements)"
            )
        sources.append(
            SourceInfo(
                key=dataset_id,
                name=dataset["title"],
                url=dataset["url"] or "",
                license=dataset["license"],
                used_for=used_for or ["local reference data"],
            )
        )
    return sources
