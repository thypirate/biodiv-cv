"""Route-level tests. Upstream adapters are stubbed so the suite never
touches the network."""

import asyncio
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter

from app.schemas import (
    ChecklistTaxon,
    Occurrence,
    Page,
    Species,
    SpeciesDetail,
    SpeciesRanking,
    SpeciesTop,
)
from app.sources import gbif, inaturalist, protectedplanet
from tests.test_normalizers import GBIF_OCCURRENCE, GBIF_SPECIES


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    cache = body["cache"]
    assert set(cache) == {
        "enabled",
        "hit_rate",
        "hits",
        "fresh",
        "coalesced",
        "writes",
        "fallbacks",
        "errors",
    }
    answered = cache["hits"] + cache["fresh"]
    expected = round(cache["hits"] / answered, 3) if answered else None
    assert cache["hit_rate"] == expected
    assert body["api_version"] == "v1"
    assert body["monitoring"]["requests_total"] >= 0


def test_api_contract_version_is_published(client):
    response = client.get("/v1/islands")
    assert response.headers["X-API-Version"] == "v1"
    schema = client.get("/openapi.json").json()
    assert schema["info"]["version"] == "1.0.1"
    assert "docs/API_VERSIONING.md" in schema["info"]["description"]
    assert client.get("/health").headers["X-API-Version"] == "v1"


def test_islands(client):
    islands = client.get("/v1/islands").json()
    assert len(islands) == 10
    assert {i["group"] for i in islands} == {"Barlavento", "Sotavento"}


def test_beaches_are_served_from_the_sqlite_seed(client):
    body = client.get("/v1/beaches").json()

    assert body["total"] == 61
    assert len(body["sources"]) == 57
    first = body["results"][0]
    assert body["sources"]["s1"]["name"]
    assert client.get(f"/v1/beaches/{first['id']}").json() == first


def test_beaches_filter_by_island(client):
    all_beaches = client.get("/v1/beaches").json()
    expected = [
        beach
        for beach in all_beaches["results"]
        if beach["island"]["href"] == "/v1/islands/boa-vista"
    ]
    assert expected
    by_id = client.get("/v1/beaches", params={"island": "boa-vista"}).json()
    by_name = client.get("/v1/beaches", params={"island": "Boa Vista"}).json()
    assert by_id["total"] == by_name["total"] == len(expected)
    assert {beach["id"] for beach in by_id["results"]} == {beach["id"] for beach in expected}
    assert client.get("/v1/beaches", params={"island": "nowhere"}).json()["total"] == 0


def test_island_species_returns_local_and_gbif_records(client, monkeypatch):
    seen = {}

    async def top_species(limit, *, island=None):
        seen["limit"] = limit
        seen["island"] = island
        return [{"key": 8894817, "count": 5}, {"key": 2481518, "count": 2}]

    loggerhead = {
        "key": 8894817,
        "scientificName": "Caretta caretta (Linnaeus, 1758)",
        "canonicalName": "Caretta caretta",
    }

    async def detail(key):
        return loggerhead if key == 8894817 else GBIF_SPECIES

    monkeypatch.setattr(gbif, "top_species", top_species)
    monkeypatch.setattr(gbif, "species_detail", detail)

    body = client.get("/v1/islands/boa-vista/species?limit=5").json()

    assert seen == {"limit": 5, "island": "Boa Vista"}
    assert body["island"]["id"] == "boa-vista"
    assert body["total"] == len(body["results"])
    assert body["gbif_limit"] == 5
    assert body["gbif_capped"] is False
    assert body["unavailable_sources"] == []
    assert "gbif" in body["sources"]
    by_name = {
        row["canonical_name"] or row["scientific_name"]: row for row in body["results"]
    }
    turtle = by_name["Caretta caretta"]
    assert turtle["gbif_key"] == 8894817
    assert turtle["occurrence_count"] == 5
    assert turtle["measurement_count"] == 68
    assert {"turtle-foundation-ar-2022", "turtle-foundation-ar-2025"} <= set(turtle["datasets"])
    assert turtle["_links"]["occurrences"]["href"] == (
        "/v1/occurrences?taxon_key=8894817&island=Boa+Vista"
    )
    assert turtle["_links"]["measurements"]["href"] == (
        "/v1/measurements?species=Caretta+caretta&island=boa-vista"
    )
    # A local species that GBIF did not return stays in the list, with no GBIF count.
    green = by_name["Chelonia mydas"]
    assert green["measurement_count"] == 1
    assert green["occurrence_count"] is None
    # A GBIF-only species keeps its key and count.
    shearwater = by_name["Calonectris edwardsii"]
    assert shearwater["occurrence_count"] == 2
    assert shearwater["measurement_count"] == 0


def test_island_species_reports_when_the_gbif_list_is_capped(client, monkeypatch):
    async def top_species(limit, *, island=None):
        return [{"key": 2481518, "count": 2}]

    async def detail(key):
        return GBIF_SPECIES

    monkeypatch.setattr(gbif, "top_species", top_species)
    monkeypatch.setattr(gbif, "species_detail", detail)

    body = client.get("/v1/islands/boa-vista/species?limit=1").json()

    assert body["gbif_limit"] == 1
    assert body["gbif_capped"] is True
    assert body["total"] == len(body["results"])


def test_island_species_survives_gbif_failure(client, monkeypatch):
    async def down(*_args, **_kwargs):
        raise HTTPException(status_code=502, detail="GBIF failed")

    monkeypatch.setattr(gbif, "top_species", down)
    body = client.get("/v1/islands/boa-vista/species").json()

    assert body["unavailable_sources"] == ["gbif"]
    assert body["gbif_capped"] is False
    assert {row["scientific_name"] for row in body["results"]} == {
        "Caretta caretta",
        "Chelonia mydas",
    }
    assert "gbif" not in body["sources"]


def test_island_stats_reports_local_and_gbif_counts(client, monkeypatch):
    seen = {}

    async def count(taxon_key=None, *, island=None):
        seen["island"] = island
        return 42

    monkeypatch.setattr(gbif, "occurrence_count", count)
    body = client.get("/v1/islands/sal/stats").json()
    measurements = client.get(
        "/v1/measurements", params={"island": "sal", "limit": 1}
    ).json()

    assert seen["island"] == "Sal"
    assert body["island"]["id"] == "sal"
    assert body["gbif_occurrences"] == 42
    assert body["protected_areas"] == 11
    assert body["beaches"] > 0
    assert body["local_measurements"] == measurements["total"] == 11
    assert body["unavailable_sources"] == []
    assert body["sources"][0] == "gbif"
    assert "ingt" in body["sources"]


def test_island_stats_survives_gbif_failure(client, monkeypatch):
    async def down(*_args, **_kwargs):
        raise HTTPException(status_code=504, detail="GBIF timed out")

    monkeypatch.setattr(gbif, "occurrence_count", down)
    body = client.get("/v1/islands/boa-vista/stats").json()

    assert body["gbif_occurrences"] is None
    assert body["unavailable_sources"] == ["gbif"]
    assert body["local_species"] == 2
    assert body["local_measurements"] == 84


def test_unknown_island_species_and_stats_404(client):
    assert client.get("/v1/islands/nope/species").status_code == 404
    assert client.get("/v1/islands/nope/stats").status_code == 404


def test_protected_area_species_lists_linked_local_measurements(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    body = client.get(
        "/v1/protected-areas/pa-reserva-natural-boa-esperanca/species"
    ).json()

    assert body["protected_area"] == "pa-reserva-natural-boa-esperanca"
    assert body["total"] == 1
    item = body["results"][0]
    assert item["scientific_name"] == "Caretta caretta"
    assert item["gbif_key"] == 8894817
    assert item["measurement_count"] == 3
    assert item["datasets"] == ["turtle-foundation-ar-2023"]
    assert body["sources"] == ["turtle-foundation-ar-2023"]
    assert client.get("/v1/protected-areas/nope/species").status_code == 404


def test_protected_area_species_finds_bundled_area_with_wdpa_enabled(client, monkeypatch):
    from app.schemas import ProtectedArea

    async def live(*, limit, with_geometry=False):
        return [
            ProtectedArea(
                id="wdpa-only",
                name="Live only",
                island="Sal",
                data_quality="wdpa",
            )
        ]

    monkeypatch.setattr(protectedplanet, "list_areas", live)
    bundled = client.get(
        "/v1/protected-areas/pa-reserva-natural-boa-esperanca/species"
    )

    assert bundled.status_code == 200
    assert bundled.json()["total"] == 1
    assert bundled.json()["results"][0]["scientific_name"] == "Caretta caretta"
    # A live-only area still resolves, with no bundled measurements to show.
    live_only = client.get("/v1/protected-areas/wdpa-only/species")
    assert live_only.status_code == 200
    assert live_only.json()["total"] == 0
    assert client.get("/v1/protected-areas/nope/species").status_code == 404


def test_sources_lists_licences(client):
    sources = {s["key"]: s for s in client.get("/v1/sources").json()}
    assert sources["gbif"]["enabled"] is True
    assert sources["protected-planet"]["requires_token"] is True


def test_protected_areas_serve_the_official_ingt_dataset(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    body = client.get("/v1/protected-areas").json()

    assert body["sources"] == ["ingt"]
    assert body["total"] == 47  # the full national network
    assert body["source"]["publisher"].startswith("Instituto Nacional")
    assert body["note"]
    assert all(a["data_quality"] == "ingt" for a in body["results"])
    assert round(body["total_area_km2"]) == 2078


def test_protected_areas_filter_by_island_and_designation(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)

    sal = client.get("/v1/protected-areas?island=Sal").json()
    assert sal["total"] == 11
    assert all(a["island"] == "Sal" for a in sal["results"])

    parks = client.get("/v1/protected-areas?designation=Parque Natural").json()
    assert parks["total"] == 13
    assert all(a["designation"] == "Parque Natural" for a in parks["results"])

    combined = client.get("/v1/protected-areas?island=Boa Vista&designation=Monumento").json()
    assert combined["total"] == 4


def test_protected_area_records_carry_real_attributes(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    area = client.get("/v1/protected-areas/pa-parque-natural-do-fogo").json()

    assert area["name"] == "Parque Natural do Fogo"
    assert area["island"] == "Fogo"
    assert area["designation"] == "Parque Natural"
    assert area["area_ha"] == pytest.approx(8459.1, abs=1)
    assert area["legal_instrument"]
    assert area["legal_instrument_url"].startswith("https://")
    # Centroid must sit on Fogo, not in the ocean off Brazil.
    assert 14.8 < area["coordinates"]["latitude"] < 15.1
    assert -24.6 < area["coordinates"]["longitude"] < -24.2
    west, south, east, north = area["bbox"]
    assert west < area["coordinates"]["longitude"] < east
    assert south < area["coordinates"]["latitude"] < north


def test_every_protected_area_centroid_is_inside_cape_verde(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    for area in client.get("/v1/protected-areas").json()["results"]:
        lat = area["coordinates"]["latitude"]
        lon = area["coordinates"]["longitude"]
        assert 14.0 < lat < 18.0, area["name"]
        assert -26.0 < lon < -22.0, area["name"]


def test_protected_area_islands_match_the_islands_endpoint(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    known = {i["name"] for i in client.get("/v1/islands").json()}
    used = {a["island"] for a in client.get("/v1/protected-areas").json()["results"]}
    assert used <= known, used - known


def test_designations_summary(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    rows = client.get("/v1/protected-areas/designations").json()
    assert {r["designation"] for r in rows} == {
        "Parque Natural",
        "Reserva Natural",
        "Reserva Natural Integral",
        "Monumento Natural",
        "Paisagem Protegida",
    }
    assert sum(r["count"] for r in rows) == 47
    assert rows[0]["count"] >= rows[-1]["count"]  # sorted by count, descending


def test_protected_area_not_found(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    assert client.get("/v1/protected-areas/nope").status_code == 404


def test_species_search(client, monkeypatch):
    async def fake(q, *, rank, limit, offset):
        return {"count": 1, "endOfRecords": True, "results": [GBIF_SPECIES]}

    monkeypatch.setattr(gbif, "search_species", fake)
    body = client.get("/v1/species/search?q=Calonectris").json()
    assert body["total"] == 1
    assert body["sources"] == ["gbif"]
    assert body["results"][0]["canonical_name"] == "Calonectris edwardsii"


def test_species_search_rejects_short_query(client):
    assert client.get("/v1/species/search?q=a").status_code == 422


def test_species_detail_merges_every_source(client, monkeypatch):
    async def detail(key):
        return GBIF_SPECIES

    async def names(key):
        return ["cagarra-de-cabo-verde"]

    async def iucn(key):
        from app.schemas import ConservationStatus

        return ConservationStatus(category="NEAR_THREATENED", code="NT")

    async def count(taxon_key=None):
        return 1078

    async def summary(name):
        from app.schemas import SpeciesSummary

        return SpeciesSummary(title="Cape Verde shearwater", extract="A seabird.")

    from app.sources import wikipedia

    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", names)
    monkeypatch.setattr(gbif, "iucn_category", iucn)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(wikipedia, "summary", summary)

    body = client.get("/v1/species/2481518").json()
    assert body["conservation"]["code"] == "NT"
    assert body["summary"]["title"] == "Cape Verde shearwater"
    assert body["occurrence_count_cv"] == 1078
    assert body["gbif_url"].endswith("/2481518")


def test_resolve_exposes_name_match_confidence(client, monkeypatch):
    from app.sources import wikipedia

    async def match(name):
        return {
            "usageKey": 2481518,
            "matchType": "EXACT",
            "confidence": 99,
            "rank": "SPECIES",
            "scientificName": "Calonectris edwardsii (Oustalet, 1883)",
            "status": "ACCEPTED",
        }

    async def detail(key):
        return GBIF_SPECIES

    async def none(*_args, **_kwargs):
        return None

    async def count(taxon_key=None):
        return 0

    monkeypatch.setattr(gbif, "match_name", match)
    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", none)
    monkeypatch.setattr(gbif, "iucn_category", none)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(wikipedia, "summary", none)

    body = client.get("/v1/species/resolve?name=Calonectris%20edwardsii").json()

    assert body["canonical_name"] == "Calonectris edwardsii"
    assert body["name_match"] == {
        "query": "Calonectris edwardsii",
        "source": "gbif",
        "match_type": "EXACT",
        "confidence": 99,
        "taxon_key": 2481518,
        "aphia_id": None,
        "matched_name": "Calonectris edwardsii (Oustalet, 1883)",
        "rank": "SPECIES",
        "status": "ACCEPTED",
        "confirmed_species": True,
    }


def test_resolve_rejects_a_higher_rank_match(client, monkeypatch):
    async def match(name):
        return {
            "usageKey": 2965320,
            "matchType": "HIGHERRANK",
            "confidence": 94,
            "rank": "GENUS",
            "scientificName": "Lotus L.",
            "status": "ACCEPTED",
        }

    async def detail(key):
        raise AssertionError("a higher-rank match must not load a species profile")

    monkeypatch.setattr(gbif, "match_name", match)
    monkeypatch.setattr(gbif, "species_detail", detail)

    response = client.get("/v1/species/resolve?name=Lotus%20latifolius")

    assert response.status_code == 404
    detail_text = response.json()["detail"]
    assert "HIGHERRANK" in detail_text
    assert "not a confirmed species" in detail_text


def test_checklist_higher_rank_match_is_not_linked_as_a_species(client):
    body = client.get(
        "/v1/checklist", params={"q": "Pseudamnicola sp.", "limit": 10}
    ).json()
    rows = [row for row in body["results"] if row["gbif_match_type"] == "HIGHERRANK"]
    assert rows
    taxon = rows[0]
    links = taxon["_links"]
    assert "conservation" not in links
    assert "occurrences" not in links
    assert links["species"]["href"].startswith("/v1/species/resolve?name=")
    assert links["species"]["href"] != f"/v1/species/{taxon['gbif_usage_key']}"


def test_species_detail_404(client, monkeypatch):
    async def missing(key):
        return None

    monkeypatch.setattr(gbif, "species_detail", missing)
    assert client.get("/v1/species/1").status_code == 404


def test_occurrences_resolve_name_to_taxon_key(client, monkeypatch):
    seen = {}

    async def match(name):
        return {"usageKey": 2481518}

    async def search(**kwargs):
        seen.update(kwargs)
        return {"count": 1, "endOfRecords": True, "results": [GBIF_OCCURRENCE]}

    monkeypatch.setattr(gbif, "match_name", match)
    monkeypatch.setattr(gbif, "search_occurrences", search)

    body = client.get("/v1/occurrences?scientific_name=Calonectris edwardsii&island=Sal").json()
    assert seen["taxon_key"] == 2481518
    assert seen["island"] == "Sal"
    assert body["results"][0]["source"] == "gbif"


def test_occurrences_geojson_returns_map_features(client, monkeypatch):
    seen = {}

    async def search(**kwargs):
        seen.update(kwargs)
        return {
            "count": 2,
            "results": [
                GBIF_OCCURRENCE,
                {
                    **GBIF_OCCURRENCE,
                    "key": 2,
                    "decimalLatitude": None,
                    "decimalLongitude": None,
                },
            ],
            "_retrieved_at": "2026-12-25T00:00:00Z",
        }

    monkeypatch.setattr(gbif, "search_occurrences", search)
    body = client.get(
        "/v1/occurrences/geojson?island=Sal&year=2026&has_coordinate=true&q=Caretta"
    ).json()

    assert seen["island"] == "Sal"
    assert seen["year"] == "2026"
    assert seen["has_coordinate"] is True
    assert body["type"] == "FeatureCollection"
    assert body["total"] == 2
    assert body["retrieved_at"] == "2026-12-25T00:00:00Z"
    assert len(body["features"]) == 1  # the record without coordinates is skipped
    feature = body["features"][0]
    assert feature["geometry"] == {"type": "Point", "coordinates": [-25.0, 16.9]}
    assert feature["properties"]["id"] == str(GBIF_OCCURRENCE["key"])
    assert feature["properties"]["scientific_name"] == GBIF_OCCURRENCE["scientificName"]


def test_occurrence_clusters_group_nearby_points(client, monkeypatch):
    rows = [
        {**GBIF_OCCURRENCE, "key": 1, "decimalLatitude": 16.91, "decimalLongitude": -25.01},
        {**GBIF_OCCURRENCE, "key": 2, "decimalLatitude": 16.92, "decimalLongitude": -25.02},
        {**GBIF_OCCURRENCE, "key": 3, "decimalLatitude": 15.10, "decimalLongitude": -23.60},
    ]
    seen = {}

    async def search(**kwargs):
        seen.update(kwargs)
        return {
            "count": 10,
            "results": rows,
            "_retrieved_at": "2026-12-25T00:00:00Z",
        }

    monkeypatch.setattr(gbif, "search_occurrences", search)
    body = client.get(
        "/v1/occurrences/clusters?cell_size=0.5&island=Sal&has_coordinate=true"
    ).json()

    assert seen["island"] == "Sal"
    assert seen["has_coordinate"] is True
    assert body["type"] == "FeatureCollection"
    assert body["total"] == 10
    assert [feature["properties"]["count"] for feature in body["features"]] == [2, 1]
    first = body["features"][0]["geometry"]["coordinates"]
    assert first == [-25.015, 16.915]
    assert body["features"][1]["geometry"]["coordinates"] == [-23.6, 15.1]


def test_protected_areas_geojson_uses_bbox_when_no_polygon(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    body = client.get("/v1/protected-areas/geojson?island=Sal").json()

    assert body["type"] == "FeatureCollection"
    assert body["total"] == 11
    assert body["sources"] == ["ingt"]
    feature = body["features"][0]
    assert feature["geometry"]["type"] == "Polygon"
    assert len(feature["geometry"]["coordinates"][0]) == 5
    assert feature["properties"]["geometry_source"] == "bbox"
    assert feature["properties"]["island"] == "Sal"
    assert feature["bbox"]


def test_protected_areas_geojson_uses_source_polygon(client, monkeypatch):
    from app.schemas import ProtectedArea

    geometry = {
        "type": "Polygon",
        "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
    }

    async def live(*, limit, with_geometry=False):
        assert limit == 100
        assert with_geometry is True
        return [
            ProtectedArea(
                id="pa-test",
                name="Test area",
                bbox=[0, 0, 1, 1],
                geometry=geometry,
                data_quality="wdpa",
            )
        ]

    monkeypatch.setattr(protectedplanet, "list_areas", live)
    body = client.get("/v1/protected-areas/geojson").json()

    assert body["sources"] == ["protected-planet"]
    assert body["features"][0]["geometry"] == geometry
    assert body["features"][0]["properties"]["geometry_source"] == "polygon"


def test_occurrences_unknown_name_404(client, monkeypatch):
    async def match(name):
        return None

    monkeypatch.setattr(gbif, "match_name", match)
    assert client.get("/v1/occurrences?scientific_name=Nope nope").status_code == 404


@pytest.mark.parametrize("limit", [0, 301])
def test_occurrences_limit_bounds(client, limit):
    assert client.get(f"/v1/occurrences?limit={limit}").status_code == 422


def test_observations_translate_offset_to_page(client, monkeypatch):
    seen = {}

    async def obs(**kwargs):
        seen.update(kwargs)
        return {"total_results": 100, "results": []}

    monkeypatch.setattr(inaturalist, "observations", obs)
    client.get("/v1/observations?limit=20&offset=40")
    assert seen["page"] == 3
    assert seen["per_page"] == 20


def test_species_carries_hypermedia_links(client, monkeypatch):
    async def fake(q, *, rank, limit, offset):
        return {"count": 100, "endOfRecords": False, "results": [GBIF_SPECIES]}

    monkeypatch.setattr(gbif, "search_species", fake)
    body = client.get("/v1/species/search?q=Calonectris&limit=10&offset=10").json()

    page = body["_links"]
    assert page["self"]["href"] == "/v1/species/search?q=Calonectris&limit=10&offset=10"
    assert page["prev"]["href"].endswith("offset=0")
    assert page["next"]["href"].endswith("offset=20")
    assert page["first"]["href"].endswith("offset=0")

    species = body["results"][0]["_links"]
    assert species["self"]["href"] == "/v1/species/2481518"
    assert species["conservation"]["href"] == "/v1/species/2481518/conservation"
    assert species["occurrences"]["href"] == "/v1/occurrences?taxon_key=2481518"
    assert species["gbif"]["href"].startswith("https://www.gbif.org/")


def test_last_page_has_no_next_link(client, monkeypatch):
    async def fake(q, *, rank, limit, offset):
        return {"count": 5, "endOfRecords": True, "results": []}

    monkeypatch.setattr(gbif, "search_species", fake)
    page = client.get("/v1/species/search?q=Calonectris&limit=10").json()["_links"]
    assert "next" not in page
    assert "prev" not in page


def test_occurrence_links_point_back_at_the_taxon(client, monkeypatch):
    async def search(**kwargs):
        return {"count": 1, "endOfRecords": True, "results": [GBIF_OCCURRENCE]}

    monkeypatch.setattr(gbif, "search_occurrences", search)
    links = client.get("/v1/occurrences").json()["results"][0]["_links"]
    assert links["species"]["href"] == "/v1/species/1234"
    assert links["species_occurrences"]["href"] == "/v1/occurrences?taxon_key=1234"
    assert links["source_record"]["href"].startswith("https://www.gbif.org/occurrence/")


def test_observation_without_gbif_key_links_to_resolve(client, monkeypatch):
    from tests.test_normalizers import INAT_OBSERVATION

    async def obs(**kwargs):
        return {"total_results": 1, "results": [INAT_OBSERVATION]}

    monkeypatch.setattr(inaturalist, "observations", obs)
    links = client.get("/v1/observations").json()["results"][0]["_links"]
    assert links["species"]["href"] == "/v1/species/resolve?name=Junonia+oenone"


def test_reference_endpoints_have_no_links(client, monkeypatch):
    async def no_token(**_):
        return None

    monkeypatch.setattr(protectedplanet, "list_areas", no_token)
    assert "_links" not in client.get("/v1/protected-areas").json()
    assert all("_links" not in i for i in client.get("/v1/islands").json())


def test_stats_survives_inaturalist_being_down(client, monkeypatch):
    """A national overview should not go dark because one secondary counter
    is unavailable — the GBIF figures are still perfectly good."""

    async def gbif_total(taxon_key=None):
        return 242334

    async def gbif_facets(fields, *, facet_limit=12):
        return {"KINGDOM_KEY": [{"key": "1", "count": 159368}]}

    async def inat_down():
        raise HTTPException(status_code=504, detail="iNaturalist did not respond in time")

    monkeypatch.setattr(gbif, "occurrence_count", gbif_total)
    monkeypatch.setattr(gbif, "facets", gbif_facets)
    monkeypatch.setattr(inaturalist, "observation_count", inat_down)

    body = client.get("/v1/occurrences/stats").json()
    assert body["gbif_occurrences"] == 242334
    assert body["inaturalist_observations"] is None
    assert body["unavailable_sources"] == ["inaturalist"]
    assert body["sources"] == ["gbif"]
    assert body["by_kingdom"] == [{"kingdom": "Animalia", "count": 159368}]


@pytest.mark.parametrize(
    ("key", "kingdom"),
    [
        (0, "incertae sedis"),
        (1, "Animalia"),
        (2, "Archaea"),
        (3, "Bacteria"),
        (4, "Chromista"),
        (5, "Fungi"),
        (6, "Plantae"),
        (7, "Protozoa"),
        (8, "Viruses"),
    ],
)
def test_occurrence_stats_maps_gbif_kingdom_keys(client, monkeypatch, key, kingdom):
    """Each GBIF Backbone kingdom key must map to its real kingdom name."""
    from unittest.mock import AsyncMock

    monkeypatch.setattr(gbif, "occurrence_count", AsyncMock(return_value=1))
    monkeypatch.setattr(
        gbif,
        "facets",
        AsyncMock(return_value={"KINGDOM_KEY": [{"key": str(key), "count": 5}]}),
    )
    monkeypatch.setattr(inaturalist, "observation_count", AsyncMock(return_value=None))

    body = client.get("/v1/occurrences/stats").json()

    assert body["by_kingdom"] == [{"kingdom": kingdom, "count": 5}]


def test_upstream_routes_have_strict_rate_limit(client, monkeypatch):
    async def no_status(_key):
        return None

    monkeypatch.setattr(gbif, "iucn_category", no_status)
    responses = [client.get("/v1/species/1/conservation") for _ in range(21)]
    codes = [r.status_code for r in responses]

    assert 429 not in codes[:20]
    assert codes[20] == 429
    assert responses[20].json()["error"].startswith("Rate limit exceeded: ")


def test_router_routes_get_the_default_rate_limit(client):
    # Default limits don't reach router routes on this FastAPI version,
    # so every route needs an explicit @limiter.limit (or @limiter.exempt).
    codes = [client.get("/v1/islands").status_code for _ in range(121)]

    assert 429 not in codes[:120]
    assert codes[120] == 429


def test_health_is_never_rate_limited(client):
    codes = {client.get("/health").status_code for _ in range(150)}
    assert codes == {200}


def test_rate_limit_ignores_forwarded_headers_from_untrusted_peers(monkeypatch):
    """X-Forwarded-For is forgeable by anyone who can reach the service, so it
    counts for nothing unless the connection came from a trusted proxy.
    Keying on it unconditionally let a client reset their limit with a header."""
    from starlette.datastructures import Headers
    from starlette.requests import Request

    from app.config import settings
    from app.rate_limiter import client_ip

    def request_with(headers, client=("10.0.0.1", 0)):
        return Request({"type": "http", "headers": Headers(headers).raw, "client": client})

    spoofed = request_with({"x-forwarded-for": "1.2.3.4, 5.6.7.8, 9.9.9.9"})

    monkeypatch.setattr(settings, "trusted_proxies", [])
    assert client_ip(spoofed) == "10.0.0.1", "a forged header must not become the key"

    # Behind a trusted proxy, the entry it appended is the real client.
    monkeypatch.setattr(settings, "trusted_proxies", ["*"])
    assert client_ip(spoofed) == "9.9.9.9"
    assert client_ip(request_with({"x-forwarded-for": "203.0.113.5"})) == "203.0.113.5"
    assert client_ip(request_with({})) == "10.0.0.1"

    # Trust can be narrowed to the networks the proxy actually connects from.
    monkeypatch.setattr(settings, "trusted_proxies", ["10.0.0.0/8"])
    assert client_ip(spoofed) == "9.9.9.9"
    monkeypatch.setattr(settings, "trusted_proxies", ["192.168.0.0/16"])
    assert client_ip(spoofed) == "10.0.0.1"


@pytest.mark.parametrize("trusted, header, real_ip, expected", [
    (["*"], "X-Real-IP", "203.0.113.5", "203.0.113.5"),
    (["*"], "X-Real-IP", "2001:DB8:0::1", "2001:db8::1"),
    # Without a usable address, the last X-Forwarded-For entry still counts.
    (["*"], "X-Real-IP", "not-an-address", "9.9.9.9"),
    (["*"], "X-Real-IP", "", "9.9.9.9"),
    (["*"], "X-Real-IP", None, "9.9.9.9"),
    (["*"], None, "203.0.113.5", "9.9.9.9"),
    # An untrusted peer can write any header, so none of them counts.
    ([], "X-Real-IP", "203.0.113.5", "10.0.0.1"),
])
def test_client_ip_header_is_used_only_when_set_trusted_and_valid(
    monkeypatch, trusted, header, real_ip, expected
):
    from starlette.datastructures import Headers
    from starlette.requests import Request

    from app.config import settings
    from app.rate_limiter import client_ip

    headers = {"x-forwarded-for": "1.2.3.4, 9.9.9.9", "cf-connecting-ip": "198.51.100.7"}
    if real_ip is not None:
        headers["x-real-ip"] = real_ip
    request = Request({"type": "http", "headers": Headers(headers).raw, "client": ("10.0.0.1", 0)})
    monkeypatch.setattr(settings, "trusted_proxies", trusted)
    monkeypatch.setattr(settings, "client_ip_header", header)

    assert client_ip(request) == expected


def test_visitors_behind_the_same_proxies_get_separate_limits(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "trusted_proxies", ["*"])
    monkeypatch.setattr(settings, "client_ip_header", "X-Real-IP")

    def get(visitor, proxy):
        headers = {"X-Real-IP": visitor, "X-Forwarded-For": proxy}
        return client.get("/v1/islands", headers=headers).status_code

    # One visitor has one limit, whichever proxy address the request used.
    codes = [get("203.0.113.5", f"172.16.0.{i % 2}") for i in range(121)]
    assert 429 not in codes[:120]
    assert codes[120] == 429
    # Another visitor arriving through the same proxies is not blocked.
    assert get("203.0.113.6", "172.16.0.0") == 200


@pytest.mark.parametrize("offset, expected, pages", [
    (0, ["0", "1", "2"], [1]),
    (2, ["2", "3", "4"], [1, 2]),
    (3, ["3", "4", "5"], [2]),
    (5, ["5", "6"], [2, 3]),
    (6, ["6"], [3]),
    (8, [], [3]),
])
def test_exact_observation_slice(client, monkeypatch, offset, expected, pages):
    calls = []

    async def obs(*, page, per_page, **filters):
        calls.append(page)
        assert filters["year"] == 2024
        start = (page - 1) * per_page
        return {"total_results": 7, "results": [
            {"id": i} for i in range(start, min(start + per_page, 7))
        ]}

    monkeypatch.setattr(inaturalist, "observations", obs)
    response = client.get(f"/v1/observations?year=2024&limit=3&offset={offset}")
    assert response.status_code == 200
    body = response.json()
    assert [row["id"] for row in body["results"]] == expected
    assert calls == pages
    assert body["end_of_records"] == (offset + len(expected) >= 7)
    assert ("next" in body["_links"]) == (offset + 3 < 7)


@pytest.mark.parametrize("first, second, expected", [
    ("2026-10-20T12:00:00Z", "2026-10-20T13:00:00Z", "2026-10-20T12:00:00Z"),
    (None, "2026-10-20T13:00:00Z", None),
    ("2026-10-20T12:00:00Z", None, None),
])
def test_two_page_observation_slice_uses_older_timestamp(client, monkeypatch, first, second, expected):
    pages = {1: first, 2: second}

    async def obs(*, page, per_page, **filters):
        return {
            "total_results": 7,
            "results": [{"id": i} for i in range((page - 1) * per_page, page * per_page)],
            "_retrieved_at": pages.get(page),
        }

    monkeypatch.setattr(inaturalist, "observations", obs)
    response = client.get("/v1/observations?limit=3&offset=2")
    assert response.status_code == 200
    body = response.json()
    assert [row["id"] for row in body["results"]] == ["2", "3", "4"]
    assert body["retrieved_at"] == expected


@pytest.mark.parametrize("known", [0, 1078])
def test_top_reuses_facet_count(client, monkeypatch, known):
    from unittest.mock import AsyncMock

    count = AsyncMock(return_value=999)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(gbif, "top_species", AsyncMock(
        return_value=[{"key": 2481518, "count": known}]))
    monkeypatch.setattr(gbif, "species_detail", AsyncMock(return_value=GBIF_SPECIES))
    monkeypatch.setattr(gbif, "vernacular_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(gbif, "iucn_category", AsyncMock(return_value=None))
    response = client.get("/v1/species/top?limit=1")
    assert response.status_code == 200
    body = response.json()
    assert body["results"][0]["occurrence_count_cv"] == known
    assert body["unavailable"] == []
    count.assert_not_awaited()


def test_top_bounds_concurrent_detail_builds(client, monkeypatch):
    from unittest.mock import AsyncMock

    from app.routers import species as species_router

    active = 0
    peak = 0

    async def detail(key):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return GBIF_SPECIES

    rows = [{"key": 2481518 + i, "count": i} for i in range(20)]
    monkeypatch.setattr(gbif, "top_species", AsyncMock(return_value=rows))
    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(gbif, "iucn_category", AsyncMock(return_value=None))

    response = client.get("/v1/species/top?limit=20")

    assert response.status_code == 200
    assert len(response.json()["results"]) == 20
    assert 1 < peak <= species_router._TOP_CONCURRENCY


def test_top_light_fields_skip_enrichment(client, monkeypatch):
    from unittest.mock import AsyncMock

    names = AsyncMock(return_value=["cagarra-de-cabo-verde"])
    iucn = AsyncMock(return_value=None)
    monkeypatch.setattr(gbif, "top_species", AsyncMock(
        return_value=[{"key": 2481518, "count": 1078}]))
    monkeypatch.setattr(gbif, "species_detail", AsyncMock(return_value=GBIF_SPECIES))
    monkeypatch.setattr(gbif, "vernacular_names", names)
    monkeypatch.setattr(gbif, "iucn_category", iucn)

    body = client.get("/v1/species/top?limit=1&fields=light").json()

    item = body["results"][0]
    assert set(item) == {
        "_links",
        "gbif_key",
        "scientific_name",
        "canonical_name",
        "authorship",
        "rank",
        "occurrence_count_cv",
    }
    assert item["occurrence_count_cv"] == 1078
    assert item["scientific_name"] == GBIF_SPECIES["scientificName"]
    names.assert_not_awaited()
    iucn.assert_not_awaited()


def test_top_reports_species_keys_that_fail_to_load(client, monkeypatch):
    from unittest.mock import AsyncMock

    async def detail(key):
        if key == 10:
            return None  # becomes a 404 inside the detail build
        if key == 11:
            raise HTTPException(status_code=502, detail="GBIF failed")
        return GBIF_SPECIES

    monkeypatch.setattr(gbif, "top_species", AsyncMock(return_value=[
        {"key": 2481518, "count": 3},
        {"key": 10, "count": 2},
        {"key": 11, "count": 1},
    ]))
    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(gbif, "iucn_category", AsyncMock(return_value=None))

    body = client.get("/v1/species/top?limit=3").json()

    assert [item["gbif_key"] for item in body["results"]] == [2481518]
    assert body["unavailable"] == [10, 11]


def test_homepage_serves_search_page(client):
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    assert 'value="Asparagus squarrosus"' in html
    assert "/v1/checklist?" in html
    assert "/v1/species/resolve?name=Calonectris%20edwardsii" in html
    assert "edwardsiis" not in html


def test_homepage_syncs_the_query_with_the_url(client):
    """The page reads ?q= on load, writes it on each search, and listens to
    popstate so the Back button restores the previous search."""
    html = client.get("/").text
    assert 'new URLSearchParams(location.search).get("q")' in html
    assert "history.pushState" in html
    assert "history.replaceState" in html
    assert 'addEventListener("popstate"' in html


def test_homepage_clears_an_empty_query_from_the_url(client):
    """An empty search must remove ?q= from the address, not keep the old one."""
    html = client.get("/").text
    assert "updateUrl(query, push);\n        if (!query)" in html
    assert ": location.pathname;" in html


def test_homepage_offers_a_gbif_search_when_there_are_no_local_records(client):
    """An empty local result must say so and link to a GBIF search."""
    html = client.get("/").text
    assert "No local records found." in html
    assert "https://www.gbif.org/species/search?q=${encodeURIComponent(input.value.trim())}" in html
    assert "Search GBIF instead" in html


def test_homepage_clears_view_json_link_on_an_empty_search(client):
    """The view JSON link must not keep the URL of the old search."""
    html = client.get("/").text
    assert 'viewJson.removeAttribute("href");' in html
    assert 'viewJson.href = lastUrl;' in html


def test_homepage_ignores_a_stale_search_response(client):
    """A slow fetch from an older search must not overwrite newer results."""
    html = client.get("/").text
    assert "let searchToken = 0;" in html
    assert "const token = ++searchToken;" in html
    assert html.count("if (token !== searchToken) return;") == 2


def test_homepage_controls_have_labels_and_landmarks(client):
    """Screen readers need a name for each control and each landmark."""
    html = client.get("/").text
    assert '<label for="q">Search species</label>' in html
    assert '<form id="search-form" role="search">' in html
    assert '<section id="results" aria-label="Species records"></section>' in html
    assert ':focus-visible { outline:' in html


def test_homepage_status_is_a_live_region(client):
    """Search progress, errors and the no-match message must be announced."""
    html = client.get("/").text
    assert 'role="status" aria-live="polite" aria-atomic="true"' in html


def test_homepage_marks_the_results_busy_while_searching(client):
    html = client.get("/").text
    assert 'results.setAttribute("aria-busy", "true")' in html
    assert html.count('results.removeAttribute("aria-busy")') == 3


def test_homepage_offers_a_retry_button_when_a_search_fails(client):
    """A failed search must show a button that runs the same search again."""
    html = client.get("/").text
    assert '<button type="button" id="retry" hidden>Try again</button>' in html
    assert "retry.hidden = true;" in html
    assert "retry.hidden = false;" in html
    assert 'retry.addEventListener("click"' in html


def test_observations_openapi_describes_rolling_paging(client):
    schema = client.get("/openapi.json").json()
    description = schema["paths"]["/v1/observations"]["get"]["description"]
    assert "rolling view" in description
    assert "repeat or skip" in description


@pytest.mark.parametrize(
    ("path", "model"),
    [
        ("/v1/checklist", Page[ChecklistTaxon]),
        ("/v1/species/{key}", SpeciesDetail),
        ("/v1/observations", Page[Occurrence]),
        ("/v1/species/top", SpeciesTop[SpeciesDetail | SpeciesRanking]),
        ("/v1/species/search", Page[Species]),
        ("/v1/checklist/statuses", list[dict[str, Any]]),
    ],
)
def test_openapi_response_examples_match_the_response_models(client, path, model):
    schema = client.get("/openapi.json").json()
    content = schema["paths"][path]["get"]["responses"]["200"]["content"]
    media = content["application/json"]
    assert "schema" in media
    assert "example" in media
    TypeAdapter(model).validate_python(media["example"])


def test_observations_report_when_they_were_fetched(client, monkeypatch):
    """The iNaturalist response carries the fetch time; the router used to drop
    it, leaving /v1/observations the only upstream page with a null."""

    async def observations(**_kwargs):
        return {
            "results": [],
            "total_results": 0,
            "_retrieved_at": "2026-10-20T12:00:00Z",
        }

    monkeypatch.setattr(inaturalist, "observations", observations)
    body = client.get("/v1/observations").json()

    assert body["retrieved_at"] == "2026-10-20T12:00:00Z"
