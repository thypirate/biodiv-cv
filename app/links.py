from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlencode

from app.schemas import Link

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import Request

    from app.schemas import ChecklistTaxon, Measurement, Occurrence, PlaceSpecies


def species_links(key: int | None, canonical_name: str | None = None) -> dict[str, Link]:
    """Everything you can do next with a species."""
    if not key:
        return {}
    links = {
        "self": Link(href=f"/v1/species/{key}", title="Full species profile"),
        "conservation": Link(
            href=f"/v1/species/{key}/conservation", title="IUCN Red List status"
        ),
        "occurrences": Link(
            href=f"/v1/occurrences?taxon_key={key}",
            title="Records of this taxon in Cape Verde",
        ),
        "gbif": Link(href=f"https://www.gbif.org/species/{key}", title="GBIF species page"),
    }
    if canonical_name:
        query = urlencode({"scientific_name": canonical_name})
        links["observations"] = Link(
            href=f"/v1/observations?{query}", title="Community observations"
        )
        links["measurements"] = Link(
            href=f"/v1/measurements?{urlencode({'species': canonical_name})}",
            title="Figures reported for this taxon in Cape Verde",
        )
    return links


def occurrence_links(occurrence: Occurrence) -> dict[str, Link]:
    """A record points back at its taxon and out at the source record."""
    links: dict[str, Link] = {}
    if occurrence.url:
        links["source_record"] = Link(
            href=occurrence.url, title=f"Original record on {occurrence.source}"
        )
    if occurrence.aphia_id:
        links["worms"] = Link(
            href=f"https://www.marinespecies.org/aphia.php?p=taxdetails&id={occurrence.aphia_id}",
            title="WoRMS taxon record",
        )
    key = occurrence.gbif_species_key
    if key:
        links["species"] = Link(href=f"/v1/species/{key}", title="Species profile")
        links["species_occurrences"] = Link(
            href=f"/v1/occurrences?taxon_key={key}", title="Other records of this taxon"
        )
    elif occurrence.scientific_name:
        query = urlencode({"name": occurrence.scientific_name})
        links["species"] = Link(
            href=f"/v1/species/resolve?{query}", title="Resolve this name to a species"
        )
    return links


def page_links(
    request: Request, *, limit: int, offset: int, total: int | None
) -> dict[str, Link]:
    """Pagination links derived from the request that produced the page."""

    def at(new_offset: int) -> str:
        params = dict(request.query_params)
        params["limit"] = str(limit)
        params["offset"] = str(new_offset)
        return f"{request.url.path}?{urlencode(params)}"

    links = {
        "self": Link(href=at(offset), title="This page"),
        "first": Link(href=at(0), title="First page"),
    }
    if offset > 0:
        links["prev"] = Link(href=at(max(0, offset - limit)), title="Previous page")
    if total is None or offset + limit < total:
        links["next"] = Link(href=at(offset + limit), title="Next page")
    return links


def measurement_links(measurement: Measurement) -> dict[str, Link]:
    """A figure points at the place it describes and the taxon it counts."""
    links: dict[str, Link] = {
        "self": Link(
            href=f"/v1/measurements/{measurement.measurement_id}", title="This measurement"
        ),
        "dataset": Link(href="/v1/sources", title="Provenance of every source"),
    }
    if measurement.island_id:
        links["island"] = Link(href=f"/v1/islands/{measurement.island_id}", title="Island")
    if measurement.location_id:
        prefix = "/v1/beaches" if measurement.location_id.startswith("beach-") else "/v1/protected-areas"
        links["location"] = Link(href=f"{prefix}/{measurement.location_id}", title="Site")
    if measurement.gbif_usage_key:
        links["species"] = Link(
            href=f"/v1/species/{measurement.gbif_usage_key}", title="Species profile"
        )
    if measurement.scientific_name:
        query = urlencode({"species": measurement.scientific_name})
        links["species_measurements"] = Link(
            href=f"/v1/measurements?{query}", title="Other figures for this taxon"
        )
    return links


def place_species_links(
    species: PlaceSpecies,
    *,
    island_id: str | None = None,
    island_name: str | None = None,
) -> dict[str, Link]:
    """A species recorded at a place points at its profile and records there."""
    links: dict[str, Link] = {}
    key = species.gbif_key
    if key:
        links["species"] = Link(href=f"/v1/species/{key}", title="Species profile")
        query = {"taxon_key": str(key)}
        if island_name:
            query["island"] = island_name
        links["occurrences"] = Link(
            href=f"/v1/occurrences?{urlencode(query)}",
            title=(
                "Records of this taxon on this island"
                if island_name
                else "Records of this taxon in Cape Verde"
            ),
        )
        links["gbif"] = Link(
            href=f"https://www.gbif.org/species/{key}", title="GBIF species page"
        )
    else:
        encoded = urlencode({"name": species.scientific_name})
        links["species"] = Link(
            href=f"/v1/species/resolve?{encoded}", title="Resolve this name to a species"
        )
    measurement_query = {"species": species.canonical_name or species.scientific_name}
    if island_id:
        measurement_query["island"] = island_id
    links["measurements"] = Link(
        href=f"/v1/measurements?{urlencode(measurement_query)}",
        title="Figures reported for this taxon",
    )
    return links


def checklist_links(taxon: ChecklistTaxon) -> dict[str, Link]:
    """A listed taxon points at its species profile and what is recorded of it."""
    links: dict[str, Link] = {"dataset": Link(href="/v1/sources", title="Provenance of every source")}
    # A HIGHERRANK match points at a genus or family, so it must not be served
    # as if it were a species profile.
    key = None if taxon.gbif_match_type == "HIGHERRANK" else taxon.gbif_usage_key
    if key:
        links["species"] = Link(href=f"/v1/species/{key}", title="Species profile")
        links["conservation"] = Link(
            href=f"/v1/species/{key}/conservation", title="Global IUCN Red List status"
        )
        links["occurrences"] = Link(
            href=f"/v1/occurrences?taxon_key={key}", title="Records of this taxon in Cape Verde"
        )
    else:
        query = urlencode({"name": taxon.scientific_name})
        links["species"] = Link(
            href=f"/v1/species/resolve?{query}", title="Resolve this name to a species"
        )
    return links
