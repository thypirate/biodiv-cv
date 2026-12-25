from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app import database
from app.rate_limiter import limiter
from app.schemas import Beach

router = APIRouter(prefix="/v1/beaches", tags=["beaches"])

@router.get("", summary="Beaches of Cape Verde")
@limiter.limit("120/minute")
async def list_beaches(
    request: Request,
    island: str | None = Query(
        None, description="Island id or name, e.g. boa-vista or Boa Vista"
    ),
) -> dict[str, Any]:
    connection = request.app.state.database
    beaches = [Beach.model_validate(row) for row in await database.beaches(connection)]
    if island:
        needle = island.casefold()
        beaches = [
            beach
            for beach in beaches
            if needle
            in {
                (beach.island.get("name") or "").casefold(),
                (beach.island.get("href") or "").rsplit("/", 1)[-1].casefold(),
            }
        ]
    return {
        "total": len(beaches),
        "results": beaches,
        "sources": await database.beach_sources(connection),
    }

@router.get("/{beach_id}", response_model=Beach, summary="A single beach")
@limiter.limit("120/minute")
async def get_beach(request: Request, beach_id: str) -> Beach:
    row = await database.beach(request.app.state.database, beach_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Beach '{beach_id}' not found")
    return Beach.model_validate(row)
