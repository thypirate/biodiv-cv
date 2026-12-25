from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from app import database
from app.clients import optional
from app.links import page_links
from app.openapi_examples import (
    SPECIES_DETAIL_EXAMPLE,
    SPECIES_SEARCH_PAGE_EXAMPLE,
    SPECIES_TOP_EXAMPLE,
    ok_example,
)
from app.rate_limiter import limiter
from app.schemas import (
    ConservationStatus,
    NationalProtection,
    Page,
    Species,
    SpeciesDetail,
    SpeciesRanking,
    SpeciesTop,
)
from app.sources import gbif, wikipedia

router = APIRouter(prefix="/v1/species", tags=["species"])

# One detail build fans out to several upstream sources. A top-50 request
# must not start all of them at once, so bound the builds in flight.
_TOP_CONCURRENCY = 8


@router.get(
    "/search",
    response_model=Page[Species],
    summary="Search species by name",
    responses=ok_example(SPECIES_SEARCH_PAGE_EXAMPLE),
)
@limiter.limit("20/minute")
async def search(
    request: Request,
    q: str = Query(..., min_length=2, description="Scientific or common name fragment"),
    rank: str | None = Query(None, description="GBIF rank filter, e.g. SPECIES, GENUS, FAMILY"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Page[Species]:
    data = await gbif.search_species(q, rank=rank.upper() if rank else None, limit=limit, offset=offset)
    return Page[Species](
        total=data.get("count"),
        limit=limit,
        offset=offset,
        end_of_records=bool(data.get("endOfRecords")),
        results=[gbif.to_species(row) for row in data.get("results", [])],
        sources=["gbif"],
        links=page_links(request, limit=limit, offset=offset, total=data.get("count")),
        retrieved_at=data.get("_retrieved_at"),
    )


@router.get(
    "/top",
    response_model=SpeciesTop[SpeciesDetail | SpeciesRanking],
    summary="Most-recorded species in Cape Verde",
    responses=ok_example(SPECIES_TOP_EXAMPLE),
)
@limiter.limit("20/minute")
async def top(
    request: Request,
    limit: int = Query(10, ge=1, le=50),
    fields: Literal["full", "light"] = Query(
        "full", description="Use light for ranking fields only, with no enrichment calls"
    ),
) -> SpeciesTop[SpeciesDetail | SpeciesRanking]:
    counts = await gbif.top_species(limit)
    semaphore = asyncio.Semaphore(_TOP_CONCURRENCY)

    async def build(row: dict[str, Any]) -> SpeciesDetail | SpeciesRanking:
        async with semaphore:
            if fields == "light":
                return await _build_ranking(row["key"], known_count=row["count"])
            return await _build_detail(
                request.app.state.database,
                row["key"],
                with_summary=False,
                known_count=row["count"],
            )

    outcomes = await asyncio.gather(
        *(build(row) for row in counts), return_exceptions=True
    )
    results: list[SpeciesDetail | SpeciesRanking] = []
    unavailable: list[int] = []
    for row, outcome in zip(counts, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            unavailable.append(row["key"])
        else:
            results.append(outcome)
    return SpeciesTop[SpeciesDetail | SpeciesRanking](
        results=results, unavailable=unavailable
    )


@router.get("/resolve", response_model=SpeciesDetail, summary="Resolve a scientific name to a species")
@limiter.limit("20/minute")
async def resolve(request: Request,
name: str = Query(..., min_length=3)) -> SpeciesDetail:
    match = await gbif.match_name(name)
    if not match:
        raise HTTPException(status_code=404, detail=f"No GBIF backbone match for '{name}'")
    name_match = gbif.to_name_match(name, match)
    if not name_match.confirmed_species:
        raise HTTPException(
            status_code=404,
            detail=(
                f"GBIF matched '{name}' to {name_match.matched_name or 'a taxon'} "
                f"with match type {name_match.match_type} and rank "
                f"{name_match.rank or 'unknown'}; this is not a confirmed species"
            ),
        )
    detail = await _build_detail(request.app.state.database, match["usageKey"])
    return detail.model_copy(update={"name_match": name_match})


@router.get(
    "/{key}",
    response_model=SpeciesDetail,
    summary="Species profile",
    responses=ok_example(SPECIES_DETAIL_EXAMPLE),
)
@limiter.limit("20/minute")
async def detail(request: Request,
key: int) -> SpeciesDetail:
    return await _build_detail(request.app.state.database, key)


@router.get("/{key}/conservation", response_model=ConservationStatus, summary="IUCN Red List status")
@limiter.limit("20/minute")
async def conservation(request: Request, key: int) -> ConservationStatus:
    status = await gbif.iucn_category(key)
    if status is None:
        raise HTTPException(status_code=404, detail="No IUCN Red List assessment linked to this taxon")
    return status


async def _build_ranking(key: int, *, known_count: int | None) -> SpeciesRanking:
    """Light ranking item: one GBIF lookup, with no enrichment or local queries."""
    raw = await gbif.species_detail(key)
    if not raw:
        raise HTTPException(status_code=404, detail=f"GBIF species {key} not found")
    base = gbif.to_species(raw)
    return SpeciesRanking(
        gbif_key=base.gbif_key,
        scientific_name=base.scientific_name,
        canonical_name=base.canonical_name,
        authorship=base.authorship,
        rank=base.rank,
        occurrence_count_cv=known_count,
        links=base.links,
    )


async def _build_detail(
    connection,
    key: int,
    *,
    with_summary: bool = True,
    known_count: int | None = None,
) -> SpeciesDetail:
    """Fan out to every enrichment source at once, then merge."""
    raw = await gbif.species_detail(key)
    if not raw:
        raise HTTPException(status_code=404, detail=f"GBIF species {key} not found")

    base = gbif.to_species(raw)
    lookup_name = base.canonical_name or base.scientific_name

    names, status, count, summary, national_rows = await asyncio.gather(
        optional(gbif.vernacular_names(key)),
        optional(gbif.iucn_category(key)),
        gbif.occurrence_count(key) if known_count is None else _none(),
        optional(wikipedia.summary(lookup_name)) if with_summary else _none(),
        database.national_taxa(connection, key),
    )

    return SpeciesDetail(
        **base.model_dump(by_alias=True, exclude={"vernacular_names"}),
        vernacular_names=names or base.vernacular_names,
        conservation=status,
        summary=summary,
        occurrence_count_cv=known_count if known_count is not None else count,
        gbif_url=f"https://www.gbif.org/species/{key}",
        national_protection=_national_protection(national_rows),
    )


def _national_protection(rows: list[dict]) -> list[NationalProtection]:
    """Every Cape Verde listing of this taxon — often more than one.

    A local lookup, not an upstream call: the checklist is bundled and its GBIF
    keys were resolved at build time, so this cannot fail or slow the response.
    """
    return [
        NationalProtection(
            status=taxon["national_status"],
            status_label=taxon["national_status_label"],
            status_criteria=taxon["status_criteria"],
            legal_protection=taxon["legal_protection"],
            endemism=taxon["endemism"],
            verbatim_name=taxon["verbatim_name"],
            dataset_id=taxon["dataset_id"],
        )
        for taxon in rows
    ]


async def _none() -> None:
    return None
