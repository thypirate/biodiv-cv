from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from app.data.reference import local_retrieved_at, local_taxa
from app.links import checklist_links, page_links
from app.rate_limiter import limiter
from app.schemas import ChecklistTaxon, Page

router = APIRouter(prefix="/v1/checklist", tags=["checklist"])


def _matches(
    taxon: ChecklistTaxon,
    *,
    island: str | None,
    endemic: bool | None,
    status: str | None,
    dataset: str | None,
    kingdom: str | None,
    q: str | None,
) -> bool:
    if island and island not in taxon.islands:
        return False
    if endemic is not None and bool(taxon.endemism) is not endemic:
        return False
    if status and (taxon.national_status or "").upper() != status.upper():
        return False
    if dataset and taxon.dataset_id != dataset:
        return False
    if kingdom and (taxon.kingdom or "").casefold() != kingdom.casefold():
        return False
    if q:
        needle = q.casefold()
        haystack = " ".join(
            part for part in (
                taxon.verbatim_name,
                taxon.scientific_name,
                taxon.family,
                taxon.vernacular_pt,
                taxon.source_section,
            ) if part
        ).casefold()
        if needle not in haystack:
            return False
    return True


@router.get("", response_model=Page[ChecklistTaxon], summary="Taxa on Cape Verde's local checklists")
@limiter.limit("120/minute")
async def list_taxa(
    request: Request,
    island: str | None = Query(None, description="Island id; only set where a source states it"),
    endemic: bool | None = Query(None, description="Endemic to Cape Verde or Macaronesia"),
    status: str | None = Query(
        None,
        description="National category as the source prints it: CR, EN, VU, NT, LC, DD, "
        "R (Raro), I (Indeterminado), LR (Risco Baixo), PA (Desaparecido), EX (Extinto)",
    ),
    dataset: str | None = Query(None, description="Dataset id, see /v1/sources"),
    kingdom: str | None = Query(None, description="Animalia, Plantae or Fungi"),
    q: str | None = Query(None, description="Search names, family, common name and section"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[ChecklistTaxon]:
    rows = [
        taxon for taxon in local_taxa()
        if _matches(
            taxon,
            island=island,
            endemic=endemic,
            status=status,
            dataset=dataset,
            kingdom=kingdom,
            q=q,
        )
    ]
    window = [
        taxon.model_copy(update={"links": checklist_links(taxon)})
        for taxon in rows[offset : offset + limit]
    ]

    sources = sorted({taxon.dataset_id for taxon in rows})
    return Page[ChecklistTaxon](
        total=len(rows),
        limit=limit,
        offset=offset,
        end_of_records=offset + limit >= len(rows),
        results=window,
        sources=sources,
        links=page_links(request, limit=limit, offset=offset, total=len(rows)),
        retrieved_at=local_retrieved_at(sources),
    )


@router.get("/statuses", summary="National threat categories, with counts")
@limiter.limit("120/minute")
async def statuses(request: Request) -> list[dict[str, Any]]:
    """The national list keeps older categories that have no modern IUCN
    equivalent, so the label is served next to the code rather than mapped."""
    counts: dict[str, dict[str, Any]] = {}
    for taxon in local_taxa():
        if not taxon.national_status:
            continue
        row = counts.setdefault(
            taxon.national_status,
            {"status": taxon.national_status, "labels": set(), "count": 0, "endemic": 0},
        )
        row["count"] += 1
        if taxon.endemism:
            row["endemic"] += 1
        if taxon.national_status_label:
            row["labels"].add(taxon.national_status_label)

    return sorted(
        ({**row, "labels": sorted(row["labels"])} for row in counts.values()),
        key=lambda row: -row["count"],
    )
