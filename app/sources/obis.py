from __future__ import annotations

from typing import Any

from app.cache import cached_redis
from app.clients import get_json
from app.config import settings
from app.links import occurrence_links
from app.schemas import Coordinates, Occurrence, Taxonomy

# OBIS area id 36 is "Cape Verde" in https://api.obis.org/v3/area. OBIS has no
# country filter, so this area is what keeps the query inside Cape Verde and
# away from records in neighbouring waters.
CAPE_VERDE_AREA_ID = "36"


def _taxonomy(raw: dict[str, Any]) -> Taxonomy:
    return Taxonomy(
        kingdom=raw.get("kingdom"),
        phylum=raw.get("phylum"),
        **{"class": raw.get("class")},
        order=raw.get("order"),
        family=raw.get("family"),
        genus=raw.get("genus"),
    )


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def to_occurrence(raw: dict[str, Any]) -> Occurrence:
    key = raw.get("id")
    lat, lon = raw.get("decimalLatitude"), raw.get("decimalLongitude")
    coords = (
        Coordinates(
            latitude=lat,
            longitude=lon,
            uncertainty_m=raw.get("coordinateUncertaintyInMeters"),
        )
        if lat is not None and lon is not None
        else None
    )
    year = _int(raw.get("date_year"))
    event_date = raw.get("eventDate")
    if year is None and event_date and str(event_date)[:4].isdigit():
        year = int(str(event_date)[:4])
    occurrence = Occurrence(
        id=str(key),
        source="obis",
        scientific_name=raw.get("scientificName") or raw.get("originalScientificName"),
        aphia_id=_int(raw.get("aphiaID")),
        event_date=event_date,
        year=year,
        coordinates=coords,
        locality=raw.get("locality") or raw.get("waterBody"),
        basis_of_record=raw.get("basisOfRecord"),
        dataset=raw.get("datasetName"),
        dataset_key=raw.get("dataset_id"),
        recorded_by=raw.get("recordedBy"),
        license=raw.get("license"),
        url=f"https://obis.org/occurrence/{key}" if key else None,
        taxonomy=_taxonomy(raw),
    )
    occurrence.links = occurrence_links(occurrence)
    return occurrence


def _params(
    *,
    scientific_name: str | None,
    aphia_id: int | None,
    after: str | None,
    limit: int,
) -> dict[str, Any]:
    # OBIS pages by cursor: `size` and `after` (an occurrence UUID to skip up
    # to). It has no offset parameter.
    return {
        "areaid": CAPE_VERDE_AREA_ID,
        "scientificname": scientific_name,
        "taxonid": aphia_id,
        "size": limit,
        "after": after,
    }


async def _query(**params: Any) -> dict[str, Any]:
    data = await get_json(
        f"{settings.obis_base}/occurrence", params=params, source="OBIS"
    )
    return data or {}


@cached_redis()
async def occurrences(
    *,
    scientific_name: str | None = None,
    aphia_id: int | None = None,
    after: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    return await _query(
        **_params(
            scientific_name=scientific_name,
            aphia_id=aphia_id,
            after=after,
            limit=limit,
        )
    )


@cached_redis()
async def occurrence_count(
    *, scientific_name: str | None = None, aphia_id: int | None = None
) -> int:
    data = await _query(
        **_params(
            scientific_name=scientific_name,
            aphia_id=aphia_id,
            after=None,
            limit=1,
        )
    )
    return int(data.get("total") or 0)
