from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from app import database
from app.links import checklist_links, page_links
from app.openapi_examples import CHECKLIST_PAGE_EXAMPLE, CHECKLIST_STATUSES_EXAMPLE, ok_example
from app.rate_limiter import limiter
from app.schemas import ChecklistTaxon, Page

router = APIRouter(prefix="/v1/checklist", tags=["checklist"])


@router.get(
    "",
    response_model=Page[ChecklistTaxon],
    summary="Taxa on Cape Verde's local checklists",
    responses=ok_example(CHECKLIST_PAGE_EXAMPLE),
)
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
    q: str | None = Query(
        None,
        description="Search printed and accepted names, family, Portuguese and Kriolu common names and section",
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[ChecklistTaxon]:
    connection = request.app.state.database
    total, rows, sources = await database.checklist_page(
        connection,
        island=island,
        endemic=endemic,
        status=status,
        dataset=dataset,
        kingdom=kingdom,
        query=q,
        limit=limit,
        offset=offset,
    )
    taxa = [ChecklistTaxon.model_validate(row) for row in rows]
    window = [
        taxon.model_copy(update={"links": checklist_links(taxon)})
        for taxon in taxa
    ]

    return Page[ChecklistTaxon](
        total=total,
        limit=limit,
        offset=offset,
        end_of_records=offset + limit >= total,
        results=window,
        sources=sources,
        links=page_links(request, limit=limit, offset=offset, total=total),
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )


@router.get(
    "/statuses",
    summary="National threat categories, with counts",
    responses=ok_example(CHECKLIST_STATUSES_EXAMPLE),
)
@limiter.limit("120/minute")
async def statuses(request: Request) -> list[dict[str, Any]]:
    """The national list keeps older categories that have no modern IUCN
    equivalent, so the label is served next to the code rather than mapped."""
    counts: dict[str, dict[str, Any]] = {}
    rows = await database.checklist_status_rows(request.app.state.database)
    for taxon in rows:
        status = taxon["national_status"]
        row = counts.setdefault(
            status,
            {"status": status, "labels": set(), "count": 0, "endemic": 0},
        )
        row["count"] += 1
        if taxon["endemism"]:
            row["endemic"] += 1
        if taxon["national_status_label"]:
            row["labels"].add(taxon["national_status_label"])

    return sorted(
        ({**row, "labels": sorted(row["labels"])} for row in counts.values()),
        key=lambda row: -row["count"],
    )
