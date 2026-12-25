from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.clients import optional
from app.rate_limiter import limiter
from app.schemas import MarineOccurrencePage, MarineSpecies
from app.sources import obis, worms

router = APIRouter(prefix="/v1/marine", tags=["marine"])


@router.get(
    "/occurrences",
    response_model=MarineOccurrencePage,
    summary="Marine records from OBIS in Cape Verde",
    description=(
        "OBIS records in OBIS area 36 (Cape Verde). OBIS pages by cursor, so "
        "the route takes `after`, the last occurrence id of the previous page, "
        "and returns `next_after` for the next page. Many OBIS records are also "
        "published to GBIF, so this route serves OBIS only and its total is "
        "never added to the GBIF count on /v1/occurrences."
    ),
)
@limiter.limit("20/minute")
async def marine_occurrences(
    request: Request,
    scientific_name: str | None = Query(None, description="Scientific name as OBIS prints it"),
    aphia_id: int | None = Query(None, description="WoRMS AphiaID"),
    after: str | None = Query(
        None, description="Cursor: the last occurrence id of the previous page"
    ),
    limit: int = Query(20, ge=1, le=200),
) -> MarineOccurrencePage:
    data = await obis.occurrences(
        scientific_name=scientific_name,
        aphia_id=aphia_id,
        after=after,
        limit=limit,
    )
    total = data.get("total")
    raw_results = data.get("results", [])
    results = [obis.to_occurrence(row) for row in raw_results]
    end = len(raw_results) < limit or (
        after is None and total is not None and len(raw_results) >= total
    )
    last_id = raw_results[-1].get("id") if raw_results else None
    return MarineOccurrencePage(
        total=total,
        limit=limit,
        after=after,
        next_after=str(last_id) if last_id and not end else None,
        end_of_records=end,
        results=results,
        sources=["obis"],
        retrieved_at=data.get("_retrieved_at"),
    )


@router.get(
    "/species/{name}",
    response_model=MarineSpecies,
    summary="Check a marine name in WoRMS and count its OBIS records",
    description=(
        "Looks the name up in WoRMS (marine taxa only) and returns the match, "
        "the accepted name and AphiaID, and the OBIS record count in OBIS area "
        "36 (Cape Verde). The OBIS count is kept apart from GBIF "
        "counts because many records are in both. A higher-rank match is "
        "returned with `confirmed_species: false`."
    ),
)
@limiter.limit("20/minute")
async def marine_species(request: Request, name: str) -> MarineSpecies:
    record = await worms.match_name(name)
    if not record:
        raise HTTPException(status_code=404, detail=f"No WoRMS record for '{name}'")
    match = worms.to_name_match(name, record)
    accepted_aphia_id = record.get("valid_AphiaID") or match.aphia_id

    sources = ["worms"]
    unavailable: list[str] = []
    count: int | None = None
    if accepted_aphia_id is None:
        unavailable.append("obis")
    else:
        count = await optional(obis.occurrence_count(aphia_id=accepted_aphia_id))
        if count is None:
            unavailable.append("obis")
        else:
            sources.append("obis")

    return MarineSpecies(
        query=name,
        name_match=match,
        accepted_name=record.get("valid_name") or record.get("scientificname"),
        accepted_aphia_id=accepted_aphia_id,
        authority=record.get("valid_authority") or record.get("authority"),
        rank=record.get("rank"),
        taxonomic_status=record.get("status"),
        worms_url=record.get("url"),
        obis_occurrences_cv=count,
        sources=sources,
        unavailable_sources=unavailable,
        retrieved_at=record.get("_retrieved_at"),
    )
