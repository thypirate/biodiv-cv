from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app import database
from app.clients import optional
from app.data.reference import INGT_NOTE, INGT_SOURCE
from app.links import place_species_links
from app.rate_limiter import limiter
from app.schemas import (
    GeoJSONFeature,
    GeoJSONFeatureCollection,
    PlaceSpecies,
    ProtectedArea,
    ProtectedAreaSpecies,
)
from app.sources import protectedplanet

router = APIRouter(prefix="/v1/protected-areas", tags=["protected areas"])


async def _load(request: Request, *, with_geometry: bool = False) -> tuple[list[ProtectedArea], bool]:
    """Official INGT data by default; WDPA instead when a token is configured."""
    if with_geometry:
        live = await optional(protectedplanet.list_areas(limit=100, with_geometry=True))
    else:
        live = await optional(protectedplanet.list_areas(limit=100))
    if live:
        return live, True
    rows = await database.protected_areas(request.app.state.database)
    return [ProtectedArea.model_validate(row) for row in rows], False


def _filter_areas(
    areas: list[ProtectedArea],
    *,
    island: str | None,
    designation: str | None,
    marine: bool | None,
) -> list[ProtectedArea]:
    if island:
        needle = island.casefold()
        areas = [a for a in areas if a.island and needle in a.island.casefold()]
    if designation:
        needle = designation.casefold()
        areas = [a for a in areas if a.designation and needle in a.designation.casefold()]
    if marine is not None:
        areas = [a for a in areas if a.marine is marine]
    return areas


@router.get("", summary="Protected areas of Cape Verde")
@limiter.limit("120/minute")
async def list_areas(
    request: Request,
    island: str | None = Query(None, description="Filter by island name"),
    designation: str | None = Query(
        None, description="Filter by legal category, e.g. 'Parque Natural'"
    ),
    marine: bool | None = Query(None, description="WDPA only; INGT does not classify these"),
) -> dict[str, Any]:
    areas, from_wdpa = await _load(request)
    areas = _filter_areas(
        areas, island=island, designation=designation, marine=marine
    )

    return {
        "total": len(areas),
        "total_area_km2": round(sum(a.reported_area_km2 or 0 for a in areas), 1),
        "results": areas,
        "sources": ["protected-planet"] if from_wdpa else ["ingt"],
        "source": None if from_wdpa else INGT_SOURCE,
        "note": None if from_wdpa else INGT_NOTE,
    }


@router.get("/designations", summary="Legal categories, with counts")
@limiter.limit("120/minute")
async def designations(request: Request) -> list[dict[str, Any]]:
    areas, _ = await _load(request)
    counts: dict[str, dict[str, Any]] = {}
    for area in areas:
        if not area.designation:
            continue
        row = counts.setdefault(
            area.designation, {"designation": area.designation, "count": 0, "area_km2": 0.0}
        )
        row["count"] += 1
        row["area_km2"] += area.reported_area_km2 or 0
    for row in counts.values():
        row["area_km2"] = round(row["area_km2"], 1)
    return sorted(counts.values(), key=lambda r: -r["count"])


@router.get(
    "/geojson",
    response_model=GeoJSONFeatureCollection,
    summary="Protected areas as GeoJSON",
    description=(
        "Uses source polygon geometry when available; otherwise draws the bounding box "
        "and marks it in properties.geometry_source."
    ),
)
@limiter.limit("120/minute")
async def areas_geojson(
    request: Request,
    island: str | None = Query(None, description="Filter by island name"),
    designation: str | None = Query(
        None, description="Filter by legal category, e.g. 'Parque Natural'"
    ),
    marine: bool | None = Query(None, description="WDPA only; INGT does not classify these"),
) -> GeoJSONFeatureCollection:
    areas, from_wdpa = await _load(request, with_geometry=True)
    areas = _filter_areas(
        areas, island=island, designation=designation, marine=marine
    )
    features = []
    for area in areas:
        geometry = area.geometry
        geometry_source = "polygon"
        if geometry is None and area.bbox:
            west, south, east, north = area.bbox
            geometry = {
                "type": "Polygon",
                "coordinates": [
                    [
                        [west, south],
                        [east, south],
                        [east, north],
                        [west, north],
                        [west, south],
                    ]
                ],
            }
            geometry_source = "bbox"
        elif geometry is None and area.coordinates:
            geometry = {
                "type": "Point",
                "coordinates": [area.coordinates.longitude, area.coordinates.latitude],
            }
            geometry_source = "centroid"
        elif geometry is None:
            geometry_source = "none"
        features.append(
            GeoJSONFeature(
                geometry=geometry,
                bbox=area.bbox,
                properties={
                    "id": area.id,
                    "name": area.name,
                    "designation": area.designation,
                    "island": area.island,
                    "iucn_category": area.iucn_category,
                    "marine": area.marine,
                    "area_ha": area.area_ha,
                    "reported_area_km2": area.reported_area_km2,
                    "data_quality": area.data_quality,
                    "geometry_source": geometry_source,
                    "legal_instrument": area.legal_instrument,
                    "legal_instrument_url": area.legal_instrument_url,
                    "url": area.url,
                },
            )
        )
    return GeoJSONFeatureCollection(
        features=features,
        total=len(features),
        sources=["protected-planet"] if from_wdpa else ["ingt"],
    )


@router.get(
    "/{area_id}/species",
    response_model=ProtectedAreaSpecies,
    summary="Species recorded in one protected area",
    description=(
        "Species named in bundled local measurements linked to this area by "
        "location_id. Polygon containment is not used because protected-area "
        "boundaries are not bundled."
    ),
)
@limiter.limit("20/minute")
async def area_species(request: Request, area_id: str) -> ProtectedAreaSpecies:
    connection = request.app.state.database
    # Local measurements link to bundled INGT area ids, so resolve those first.
    # The live WDPA list may use other ids and must not hide them.
    bundled = await database.protected_areas(connection)
    area = next(
        (
            ProtectedArea.model_validate(row)
            for row in bundled
            if row["id"] == area_id
        ),
        None,
    )
    if area is None:
        areas, _ = await _load(request)
        area = next((item for item in areas if item.id == area_id), None)
    if area is None:
        raise HTTPException(status_code=404, detail=f"Protected area '{area_id}' not found")
    rows = await database.place_species(connection, location_id=area_id)
    results = []
    for row in rows:
        item = PlaceSpecies(
            gbif_key=row["gbif_usage_key"],
            scientific_name=row["scientific_name"],
            measurement_count=row["measurement_count"],
            datasets=row["datasets"],
        )
        results.append(
            item.model_copy(
                update={"links": place_species_links(item, island_name=area.island)}
            )
        )
    sources = sorted({dataset for row in rows for dataset in row["datasets"]})
    return ProtectedAreaSpecies(
        protected_area=area.id, total=len(results), results=results, sources=sources
    )


@router.get("/{area_id}", response_model=ProtectedArea, summary="A single protected area")
@limiter.limit("120/minute")
async def get_area(request: Request, area_id: str) -> ProtectedArea:
    areas, _ = await _load(request)
    for area in areas:
        if area.id == area_id:
            return area
    raise HTTPException(status_code=404, detail=f"Protected area '{area_id}' not found")
