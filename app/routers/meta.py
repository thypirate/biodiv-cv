from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.cache import cache_stats
from app.config import settings
from app.data.reference import ISLANDS, local_datasets, local_measurements, local_taxa
from app.schemas import Island, SourceInfo
from app.sources import protectedplanet
from app.rate_limiter import limiter

router = APIRouter(tags=["meta"])


@router.get("/health", summary="Liveness probe")
@limiter.exempt
async def health() -> dict[str, Any]:
    return {"status": "ok", "version": settings.version, "cache": cache_stats()}


@router.get("/v1/islands", response_model=list[Island], summary="The islands of Cape Verde")
@limiter.limit("120/minute")
async def islands(request: Request) -> list[Island]:
    return ISLANDS

@router.get("/v1/islands/{island_id}", response_model=Island, summary="A single island of Cape Verde")
@limiter.limit("120/minute")
async def island(request: Request, island_id: str) -> Island:
    for island in ISLANDS:
        if island.id == island_id:
            return island
    raise HTTPException(status_code=404, detail="Island not found")

@router.get("/v1/sources", response_model=list[SourceInfo], summary="Upstream data sources and licences")
@limiter.limit("120/minute")
async def sources(request: Request) -> list[SourceInfo]:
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
        *_local_sources(),
    ]


def _local_sources() -> list[SourceInfo]:
    """Every local dataset, so provenance stays visible for the bundled seed.

    These are documents and datasets held outside GBIF/iNaturalist/IUCN — a
    legal species list, national statistics, NGO monitoring reports — read from
    `app/data/local` rather than fetched. `used_for` says which endpoint serves
    each one and how many rows it contributes.
    """
    taxa_counts: dict[str, int] = {}
    for taxon in local_taxa():
        taxa_counts[taxon.dataset_id] = taxa_counts.get(taxon.dataset_id, 0) + 1
    measurement_counts: dict[str, int] = {}
    for measurement in local_measurements():
        measurement_counts[measurement.dataset_id] = (
            measurement_counts.get(measurement.dataset_id, 0) + 1
        )

    sources = []
    for dataset in local_datasets():
        used_for = []
        if taxa_counts.get(dataset.dataset_id):
            used_for.append(f"/v1/checklist ({taxa_counts[dataset.dataset_id]} taxa)")
        if measurement_counts.get(dataset.dataset_id):
            used_for.append(
                f"/v1/measurements ({measurement_counts[dataset.dataset_id]} measurements)"
            )
        sources.append(
            SourceInfo(
                key=dataset.dataset_id,
                name=dataset.title,
                url=dataset.url or "",
                license=dataset.license,
                used_for=used_for or ["local reference data"],
            )
        )
    return sources
