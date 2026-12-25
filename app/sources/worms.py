from __future__ import annotations

from typing import Any
from urllib.parse import quote

from app.cache import cached_redis
from app.clients import get_json, utc_now
from app.config import settings
from app.schemas import NameMatch

SPECIES_RANKS = {"species", "subspecies", "variety", "form", "forma", "subvariety"}


@cached_redis(ttl=settings.cache_ttl_long)
async def match_name(name: str) -> dict[str, Any] | None:
    """Exact WoRMS lookup, marine taxa only. None when WoRMS has no record."""
    data = await get_json(
        f"{settings.worms_base}/AphiaRecordsByName/{quote(name, safe='')}",
        params={"like": "false", "marine_only": "true"},
        source="WoRMS",
    )
    if not data:
        return None
    records = data if isinstance(data, list) else [data]
    record = next(
        (
            row
            for row in records
            if (row.get("scientificname") or "").casefold() == name.casefold()
        ),
        records[0],
    )
    # get_json stamps a timestamp on objects only; WoRMS answers with a list,
    # so the fetch time is added here before the value is cached.
    return {**record, "_retrieved_at": utc_now()}


def to_name_match(query: str, record: dict[str, Any]) -> NameMatch:
    matched = record.get("scientificname")
    rank = record.get("rank")
    match_type = (
        "EXACT" if (matched or "").casefold() == query.casefold() else "FUZZY"
    )
    return NameMatch(
        query=query,
        source="worms",
        match_type=match_type,
        aphia_id=record.get("AphiaID"),
        matched_name=matched,
        rank=rank,
        status=record.get("status"),
        confirmed_species=(rank or "").casefold() in SPECIES_RANKS,
    )
