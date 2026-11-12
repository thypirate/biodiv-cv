from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app import database
from app.links import measurement_links, page_links
from app.rate_limiter import limiter
from app.schemas import Measurement, Page

router = APIRouter(prefix="/v1/measurements", tags=["measurements"])


@router.get("", response_model=Page[Measurement], summary="Figures from local reports and statistics")
@limiter.limit("120/minute")
async def list_measurements(
    request: Request,
    island: str | None = Query(None, description="Island id, e.g. boa-vista"),
    species: str | None = Query(None, description="Scientific name, e.g. Caretta caretta"),
    type: str | None = Query(None, alias="type", description="A measurement_type, see /v1/measurements/types"),
    year: str | None = Query(None, description="Year the period starts in, e.g. 2025"),
    dataset: str | None = Query(None, description="Dataset id, see /v1/sources"),
    include_totals: bool = Query(
        False,
        description="Include the source's own group totals. They overlap the other rows, so "
        "they are left out by default — never sum them with their parts.",
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[Measurement]:
    connection = request.app.state.database
    total, rows, sources = await database.measurement_page(
        connection,
        island=island,
        species=species,
        type_=type,
        year=year,
        dataset=dataset,
        include_totals=include_totals,
        limit=limit,
        offset=offset,
    )
    measurements = [Measurement.model_validate(row) for row in rows]
    window = [
        measurement.model_copy(update={"links": measurement_links(measurement)})
        for measurement in measurements
    ]

    return Page[Measurement](
        total=total,
        limit=limit,
        offset=offset,
        end_of_records=offset + limit >= total,
        results=window,
        sources=sources,
        links=page_links(request, limit=limit, offset=offset, total=total),
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


@router.get("/types", summary="Measurement types in use, with counts")
@limiter.limit("120/minute")
async def types(request: Request) -> list[dict[str, Any]]:
    counts: dict[str, dict[str, Any]] = {}
    rows = await database.all_measurements(request.app.state.database)
    for row in rows:
        measurement = Measurement.model_validate(row)
        row = counts.setdefault(
            measurement.measurement_type,
            {
                "measurement_type": measurement.measurement_type,
                "count": 0,
                "units": set(),
                "datasets": set(),
            },
        )
        row["count"] += 1
        if measurement.measurement_unit:
            row["units"].add(measurement.measurement_unit)
        row["datasets"].add(measurement.dataset_id)

    return sorted(
        (
            {**row, "units": sorted(row["units"]), "datasets": sorted(row["datasets"])}
            for row in counts.values()
        ),
        key=lambda row: -row["count"],
    )


@router.get("/{measurement_id}", response_model=Measurement, summary="A single measurement")
@limiter.limit("120/minute")
async def get_measurement(request: Request, measurement_id: str) -> Measurement:
    row = await database.measurement(request.app.state.database, measurement_id)
    if row:
        measurement = Measurement.model_validate(row)
        return measurement.model_copy(update={"links": measurement_links(measurement)})
    known = {
        dataset["dataset_id"]
        for dataset in await database.local_datasets(request.app.state.database)
    }
    raise HTTPException(
        status_code=404,
        detail=f"Measurement '{measurement_id}' not found. Ids are prefixed by dataset: {sorted(known)}",
    )
