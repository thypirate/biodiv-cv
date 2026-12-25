from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request

from app import database
from app.links import checklist_links, page_links
from app.rate_limiter import limiter
from app.schemas import (
    ChecklistTaxon,
    EndemicIslandCount,
    EndemicNameCount,
    EndemicSpeciesStats,
    Page,
)

router = APIRouter(prefix="/v1/endemic-species", tags=["endemic species"])

Endemism = Literal["cabo_verde", "macaronesia"]


@router.get(
    "",
    response_model=Page[ChecklistTaxon],
    summary="Endemic species on Cape Verde's local checklists",
    description=(
        "Checklist rows whose source states endemism: Cabo Verde or Macaronesia. "
        "National categories, common names, islands and status are kept as each "
        "source prints them, never merged. A filter returns no rows when no "
        "source states that value."
    ),
)
@limiter.limit("120/minute")
async def list_endemic_species(
    request: Request,
    island: str | None = Query(None, description="Island id, where a source states it"),
    kingdom: str | None = Query(None, description="Animalia, Plantae or Fungi"),
    endemism: Annotated[
        Endemism | None, Query(description="Endemism type: cabo_verde or macaronesia")
    ] = None,
    establishment_means: str | None = Query(
        None,
        description="native, introduced, vagrant or invasive, as the source states it",
    ),
    status: str | None = Query(
        None, description="National category code as the source prints it"
    ),
    dataset: str | None = Query(None, description="Dataset id, see /v1/sources"),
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
        endemic=True,
        endemism=endemism,
        establishment_means=establishment_means,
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


def _taxon_key(row: dict[str, Any]) -> str:
    if row.get("gbif_usage_key"):
        return f"gbif:{row['gbif_usage_key']}"
    return f"name:{(row.get('scientific_name') or '').casefold()}"


def _stated_values(group: list[dict[str, Any]], field: str) -> list[str | None]:
    """Distinct values one taxon's listings state for a field.

    Blank values are not counted. When no listing states a value, the result
    is ``[None]`` so the breakdown reports those taxa under a null name.
    """
    values: dict[str, str] = {}
    for row in group:
        value = (row.get(field) or "").strip()
        if value:
            values.setdefault(value.casefold(), value)
    return list(values.values()) or [None]


def _breakdown(
    groups: list[list[dict[str, Any]]], field: str
) -> list[EndemicNameCount]:
    """Count taxa once under every value their listings state."""
    counts: dict[str | None, int] = {}
    for group in groups:
        for value in _stated_values(group, field):
            counts[value] = counts.get(value, 0) + 1
    return [
        EndemicNameCount(name=name, count=count)
        for name, count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0] or "")
        )
    ]


@router.get(
    "/stats",
    response_model=EndemicSpeciesStats,
    summary="Counts of endemic species by type, group, island and status",
    description=(
        "Counts distinct endemic taxa. Breakdowns count a taxon once under every "
        "value its listings state, so a taxon whose listings disagree appears "
        "under each value and the breakdown can sum above the total. A null "
        "name counts taxa whose listings state no value. Islands count only "
        "where a source names the island."
    ),
)
@limiter.limit("120/minute")
async def endemic_species_stats(
    request: Request,
    island: str | None = Query(None, description="Island id, where a source states it"),
    kingdom: str | None = Query(None, description="Animalia, Plantae or Fungi"),
    endemism: Annotated[
        Endemism | None, Query(description="Endemism type: cabo_verde or macaronesia")
    ] = None,
) -> EndemicSpeciesStats:
    connection = request.app.state.database
    rows = await database.all_taxa(connection, endemic=True)
    if island:
        rows = [row for row in rows if island in (row.get("islands") or [])]
    if kingdom:
        rows = [
            row
            for row in rows
            if (row.get("kingdom") or "").casefold() == kingdom.casefold()
        ]
    if endemism:
        rows = [
            row
            for row in rows
            if (row.get("endemism") or "").strip().casefold() == endemism
        ]

    taxa_by_key: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        taxa_by_key.setdefault(_taxon_key(row), []).append(row)
    groups = list(taxa_by_key.values())

    islands = await database.islands(connection)
    island_names = {item["id"]: item["name"] for item in islands}
    island_order = {item["id"]: index for index, item in enumerate(islands)}
    island_counts: dict[str, int] = {}
    unstated = 0
    for group in groups:
        listed = {
            island_id
            for row in group
            for island_id in (row.get("islands") or [])
        }
        if not listed:
            unstated += 1
        for island_id in listed:
            island_counts[island_id] = island_counts.get(island_id, 0) + 1

    sources = sorted({row["dataset_id"] for row in rows})
    return EndemicSpeciesStats(
        total=len(groups),
        listings=len(rows),
        by_endemism=_breakdown(groups, "endemism"),
        by_kingdom=_breakdown(groups, "kingdom"),
        by_establishment_means=_breakdown(groups, "establishment_means"),
        by_national_status=_breakdown(groups, "national_status"),
        by_island=[
            EndemicIslandCount(
                island_id=island_id, island=island_names.get(island_id, island_id), count=count
            )
            for island_id, count in sorted(
                island_counts.items(),
                key=lambda item: (island_order.get(item[0], 99), item[0]),
            )
        ],
        islands_unstated=unstated,
        sources=sources,
        retrieved_at=await database.local_retrieved_at(connection, sources),
    )
