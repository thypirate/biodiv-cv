"""Route and source tests for the marine sources (OBIS, WoRMS)."""

import asyncio

import httpx
from fastapi import HTTPException

from app import clients
from app.sources import obis, worms

OBIS_OCCURRENCE = {
    "id": "0000-obis-uuid",
    "scientificName": "Caretta caretta (Linnaeus, 1758)",
    "originalScientificName": "Caretta caretta",
    "aphiaID": 137205,
    "decimalLatitude": 16.12,
    "decimalLongitude": -23.61,
    "coordinateUncertaintyInMeters": 250,
    "eventDate": "2023-07-14",
    "date_year": 2023,
    "locality": "Southern coast",
    "basisOfRecord": "HumanObservation",
    "datasetName": "Sea turtle sightings",
    "dataset_id": "ds-1",
    "recordedBy": "observer",
    "license": "CC0 1.0",
    "kingdom": "Animalia",
    "phylum": "Chordata",
    "class": "Reptilia",
    "order": "Testudines",
    "family": "Cheloniidae",
    "genus": "Caretta",
}

WORMS_RECORD = {
    "AphiaID": 137205,
    "url": "https://marinespecies.org/aphia.php?p=taxdetails&id=137205",
    "scientificname": "Caretta caretta",
    "authority": "(Linnaeus, 1758)",
    "status": "accepted",
    "rank": "Species",
    "valid_AphiaID": 137205,
    "valid_name": "Caretta caretta",
    "valid_authority": "(Linnaeus, 1758)",
}


def test_obis_occurrence_normalises():
    occ = obis.to_occurrence(OBIS_OCCURRENCE)

    assert occ.source == "obis"
    assert occ.id == "0000-obis-uuid"
    assert occ.aphia_id == 137205
    assert occ.coordinates.latitude == 16.12
    assert occ.coordinates.longitude == -23.61
    assert occ.year == 2023
    assert occ.dataset == "Sea turtle sightings"
    assert occ.dataset_key == "ds-1"
    assert occ.taxonomy.class_ == "Reptilia"
    assert occ.url == "https://obis.org/occurrence/0000-obis-uuid"
    assert occ.links["source_record"].title == "Original record on obis"
    assert occ.links["worms"].href.endswith("id=137205")


def test_obis_query_uses_the_cape_verde_area_and_after_cursor(monkeypatch):
    seen = {}

    async def fake_get_json(url, *, params=None, source="upstream"):
        seen.update(url=url, params=params or {}, source=source)
        return {"total": 0, "results": []}

    monkeypatch.setattr(obis, "get_json", fake_get_json)
    asyncio.run(
        obis.occurrences(
            scientific_name="Caretta caretta",
            aphia_id=137205,
            after="cursor-uuid",
            limit=5,
        )
    )

    assert seen["url"].endswith("/occurrence")
    assert seen["source"] == "OBIS"
    assert seen["params"]["areaid"] == "36"
    assert seen["params"]["scientificname"] == "Caretta caretta"
    assert seen["params"]["taxonid"] == 137205
    assert seen["params"]["size"] == 5
    assert seen["params"]["after"] == "cursor-uuid"
    # The v3 spec has no offset or geometry parameter for this query.
    assert "from" not in seen["params"]
    assert "offset" not in seen["params"]
    assert "geometry" not in seen["params"]


def test_worms_match_name_returns_none_on_no_record(monkeypatch):
    async def empty(url, *, params=None, source="upstream"):
        assert params == {"like": "false", "marine_only": "true"}

    monkeypatch.setattr(worms, "get_json", empty)
    assert asyncio.run(worms.match_name("Not a taxon")) is None


def test_worms_match_name_stamps_the_fetch_time(monkeypatch):
    async def record(url, *, params=None, source="upstream"):
        return [WORMS_RECORD]

    monkeypatch.setattr(worms, "get_json", record)
    matched = asyncio.run(worms.match_name("Caretta caretta"))

    assert matched["AphiaID"] == 137205
    assert matched["_retrieved_at"]
    match = worms.to_name_match("Caretta caretta", matched)
    assert match.source == "worms"
    assert match.match_type == "EXACT"
    assert match.aphia_id == 137205
    assert match.confirmed_species is True
    genus = worms.to_name_match("Caretta", {**WORMS_RECORD, "rank": "Genus"})
    assert genus.confirmed_species is False


def test_get_json_returns_none_for_no_content(monkeypatch):
    async def handler(request):
        return httpx.Response(204)

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            monkeypatch.setattr(clients, "_client", http)
            return await clients.get_json("https://example.test/name", source="test")

    assert asyncio.run(call()) is None


def test_marine_occurrences_pages_with_an_after_cursor(client, monkeypatch):
    seen = {}
    second = {**OBIS_OCCURRENCE, "id": "0001-obis-uuid"}

    async def fake(*, scientific_name=None, aphia_id=None, after=None, limit=20):
        seen.update(
            scientific_name=scientific_name,
            aphia_id=aphia_id,
            after=after,
            limit=limit,
        )
        return {
            "total": 30,
            "results": [OBIS_OCCURRENCE, second],
            "_retrieved_at": "2026-12-25T00:00:00Z",
        }

    monkeypatch.setattr(obis, "occurrences", fake)
    body = client.get(
        "/v1/marine/occurrences",
        params={"scientific_name": "Caretta caretta", "limit": 2},
    ).json()

    assert seen == {
        "scientific_name": "Caretta caretta",
        "aphia_id": None,
        "after": None,
        "limit": 2,
    }
    assert body["total"] == 30
    assert body["sources"] == ["obis"]
    assert body["retrieved_at"] == "2026-12-25T00:00:00Z"
    assert body["after"] is None
    assert body["next_after"] == "0001-obis-uuid"
    assert body["end_of_records"] is False
    row = body["results"][0]
    assert row["source"] == "obis"
    assert row["aphia_id"] == 137205

    client.get(
        "/v1/marine/occurrences",
        params={"scientific_name": "Caretta caretta", "limit": 2, "after": "0001-obis-uuid"},
    )
    assert seen["after"] == "0001-obis-uuid"


def test_marine_occurrences_marks_the_last_page(client, monkeypatch):
    async def fake(*, scientific_name=None, aphia_id=None, after=None, limit=20):
        return {
            "total": 1,
            "results": [OBIS_OCCURRENCE],
            "_retrieved_at": "2026-12-25T00:00:00Z",
        }

    monkeypatch.setattr(obis, "occurrences", fake)
    body = client.get("/v1/marine/occurrences").json()

    assert body["end_of_records"] is True
    assert body["next_after"] is None


def test_marine_species_returns_worms_match_and_obis_count(client, monkeypatch):
    calls = {}

    async def match(name):
        assert name == "Caretta caretta"
        return {**WORMS_RECORD, "_retrieved_at": "2026-12-25T00:00:00Z"}

    async def count(*, scientific_name=None, aphia_id=None):
        calls["aphia_id"] = aphia_id
        return 12

    monkeypatch.setattr(worms, "match_name", match)
    monkeypatch.setattr(obis, "occurrence_count", count)

    body = client.get("/v1/marine/species/Caretta%20caretta").json()

    assert calls["aphia_id"] == 137205
    assert body["query"] == "Caretta caretta"
    assert body["accepted_name"] == "Caretta caretta"
    assert body["accepted_aphia_id"] == 137205
    assert body["taxonomic_status"] == "accepted"
    assert body["worms_url"].endswith("id=137205")
    assert body["obis_occurrences_cv"] == 12
    assert body["sources"] == ["worms", "obis"]
    assert body["unavailable_sources"] == []
    assert body["retrieved_at"] == "2026-12-25T00:00:00Z"
    assert body["name_match"]["source"] == "worms"
    assert body["name_match"]["confirmed_species"] is True


def test_marine_species_marks_a_genus_match_as_not_confirmed(client, monkeypatch):
    async def match(name):
        return {**WORMS_RECORD, "rank": "Genus", "scientificname": "Caretta"}

    async def count(*, scientific_name=None, aphia_id=None):
        return 3

    monkeypatch.setattr(worms, "match_name", match)
    monkeypatch.setattr(obis, "occurrence_count", count)

    body = client.get("/v1/marine/species/Caretta").json()

    assert body["name_match"]["rank"] == "Genus"
    assert body["name_match"]["confirmed_species"] is False


def test_marine_species_404_when_worms_has_no_record(client, monkeypatch):
    async def missing(name):
        return None

    monkeypatch.setattr(worms, "match_name", missing)
    response = client.get("/v1/marine/species/Not%20a%20taxon")

    assert response.status_code == 404
    assert "WoRMS" in response.json()["detail"]


def test_marine_species_survives_obis_failure(client, monkeypatch):
    async def match(name):
        return {**WORMS_RECORD, "_retrieved_at": "2026-12-25T00:00:00Z"}

    async def down(*, scientific_name=None, aphia_id=None):
        raise HTTPException(status_code=502, detail="OBIS failed")

    monkeypatch.setattr(worms, "match_name", match)
    monkeypatch.setattr(obis, "occurrence_count", down)

    body = client.get("/v1/marine/species/Caretta%20caretta").json()

    assert body["accepted_name"] == "Caretta caretta"
    assert body["obis_occurrences_cv"] is None
    assert body["sources"] == ["worms"]
    assert body["unavailable_sources"] == ["obis"]


def test_sources_list_obis_and_worms_with_licences_and_overlap_note(client):
    sources = {source["key"]: source for source in client.get("/v1/sources").json()}

    obis_source = sources["obis"]
    assert obis_source["license"] == "Per-dataset (CC0 / CC BY / CC BY-NC)"
    assert "GBIF" in obis_source["notes"]
    assert obis_source["citation"]

    worms_source = sources["worms"]
    assert worms_source["license"] == "CC BY 4.0"
    assert worms_source["citation"]
    assert worms_source["used_for"]
