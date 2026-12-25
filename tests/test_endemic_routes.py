"""Route tests for the endemic species explorer over the bundled checklist."""

from app.data.reference import ISLANDS


def test_endemic_species_lists_only_endemic_taxa(client):
    body = client.get("/v1/endemic-species", params={"limit": 500}).json()

    assert body["total"] > 500
    assert all(row["endemism"] for row in body["results"])
    romeiras = client.get(
        "/v1/endemic-species", params={"dataset": "romeiras-2015", "limit": 500}
    ).json()
    assert romeiras["total"] == 94
    assert {row["dataset_id"] for row in romeiras["results"]} == {"romeiras-2015"}

    assert body["retrieved_at"]
    assert body["results"][0]["_links"]["species"]["href"].startswith("/v1/species/")


def test_endemic_species_filters_by_kingdom_endemism_and_text(client):
    plants = client.get(
        "/v1/endemic-species", params={"kingdom": "Plantae", "limit": 500}
    ).json()
    assert plants["total"] > 0
    assert all(row["kingdom"] == "Plantae" for row in plants["results"])

    cabo_verde = client.get(
        "/v1/endemic-species", params={"endemism": "cabo_verde", "limit": 1}
    ).json()
    assert cabo_verde["total"] > 500

    # No bundled source states Macaronesian endemism yet; the filter stays honest.
    macaronesia = client.get(
        "/v1/endemic-species", params={"endemism": "macaronesia"}
    ).json()
    assert macaronesia["total"] == 0
    assert macaronesia["results"] == []

    searched = client.get(
        "/v1/endemic-species", params={"q": "Asparagus squarrosus"}
    ).json()
    assert "Asparagus squarrosus" in {
        row["scientific_name"] for row in searched["results"]
    }


def test_endemic_species_island_filter_uses_stated_islands_only(client):
    # The bundled sources state a count of islands, not their names, so no row
    # may be assigned to an island that no source names.
    for island in ISLANDS:
        body = client.get(
            "/v1/endemic-species", params={"island": island.id, "limit": 1}
        ).json()
        assert body["total"] == 0
        assert body["results"] == []


def test_endemic_species_paginates_with_links(client):
    first = client.get("/v1/endemic-species", params={"limit": 2}).json()
    second = client.get(
        "/v1/endemic-species", params={"limit": 2, "offset": 2}
    ).json()

    assert first["end_of_records"] is False
    assert "next" in first["_links"]
    assert {row["verbatim_name"] for row in first["results"]}.isdisjoint(
        {row["verbatim_name"] for row in second["results"]}
    )


def test_endemic_species_stats_count_distinct_taxa(client):
    body = client.get("/v1/endemic-species/stats").json()
    listed = client.get("/v1/endemic-species", params={"limit": 1}).json()

    assert body["total"] > 500
    assert body["listings"] == listed["total"]
    assert body["total"] < body["listings"]
    assert body["by_endemism"] == [{"name": "cabo_verde", "count": body["total"]}]
    assert sum(row["count"] for row in body["by_kingdom"]) == body["total"]
    # Every taxon either states a value or lands in the null bucket.
    assert sum(row["count"] for row in body["by_establishment_means"]) == body["total"]
    unstated_means = [
        row for row in body["by_establishment_means"] if row["name"] is None
    ]
    assert len(unstated_means) == 1
    assert unstated_means[0]["count"] > 0
    assert body["by_island"] == []
    assert body["islands_unstated"] == body["total"]
    assert body["sources"] == [
        "decreto-lei-8-2022",
        "romeiras-2015",
    ]
    assert body["retrieved_at"]


def test_endemic_species_stats_apply_filters(client):
    plants = client.get(
        "/v1/endemic-species/stats", params={"kingdom": "Plantae"}
    ).json()
    everything = client.get("/v1/endemic-species/stats").json()

    assert 0 < plants["total"] < everything["total"]
    assert {row["name"] for row in plants["by_kingdom"]} == {"Plantae"}

    macaronesia = client.get(
        "/v1/endemic-species/stats", params={"endemism": "macaronesia"}
    ).json()
    assert macaronesia["total"] == 0
    assert macaronesia["sources"] == []


def test_endemic_species_stats_count_every_stated_value(client):
    # Three taxa have listings that state different national categories, so
    # the breakdown sums above the taxon total and holds both values.
    body = client.get("/v1/endemic-species/stats").json()

    assert sum(row["count"] for row in body["by_national_status"]) > body["total"]
    names = {row["name"] for row in body["by_national_status"]}
    assert {"DD", "NE"} <= names
    assert None in names


def test_endemic_species_stats_count_every_listing_value_and_island(
    client, monkeypatch
):
    from app import database

    rows = [
        {
            "dataset_id": "source-a",
            "scientific_name": "Taxon alpha",
            "gbif_usage_key": 1,
            "kingdom": "Plantae",
            "endemism": "cabo_verde",
            "establishment_means": "native",
            "national_status": "NT",
            "islands": ["santiago"],
        },
        {
            "dataset_id": "source-b",
            "scientific_name": "Taxon alpha",
            "gbif_usage_key": 1,
            "kingdom": "Plantae",
            "endemism": "cabo_verde",
            "establishment_means": "introduced",
            "national_status": "EN",
            "islands": ["sal", "santiago"],
        },
        {
            "dataset_id": "source-a",
            "scientific_name": "Taxon beta",
            "gbif_usage_key": None,
            "kingdom": "Plantae",
            "endemism": "cabo_verde",
            "establishment_means": None,
            "national_status": None,
            "islands": [],
        },
        {
            "dataset_id": "source-a",
            "scientific_name": "Taxon gamma",
            "gbif_usage_key": 3,
            "kingdom": "Plantae",
            "endemism": "cabo_verde",
            "establishment_means": "native",
            "national_status": "EN",
            "islands": ["sal"],
        },
        {
            "dataset_id": "source-b",
            "scientific_name": "Taxon gamma",
            "gbif_usage_key": 3,
            "kingdom": "Plantae",
            "endemism": "cabo_verde",
            "establishment_means": "native",
            "national_status": "EN",
            "islands": ["sal"],
        },
    ]

    async def fake_all_taxa(connection, *, endemic=None):
        return rows

    async def fake_islands(connection):
        return [
            {"id": "santiago", "name": "Santiago"},
            {"id": "sal", "name": "Sal"},
        ]

    monkeypatch.setattr(database, "all_taxa", fake_all_taxa)
    monkeypatch.setattr(database, "islands", fake_islands)

    body = client.get("/v1/endemic-species/stats").json()

    assert body["total"] == 3
    assert body["listings"] == 5
    assert body["by_kingdom"] == [{"name": "Plantae", "count": 3}]
    assert sorted(body["by_establishment_means"], key=lambda row: row["name"] or "") == [
        {"name": None, "count": 1},
        {"name": "introduced", "count": 1},
        {"name": "native", "count": 2},
    ]
    assert sorted(body["by_national_status"], key=lambda row: row["name"] or "") == [
        {"name": None, "count": 1},
        {"name": "EN", "count": 2},
        {"name": "NT", "count": 1},
    ]
    assert body["by_island"] == [
        {"island_id": "santiago", "island": "Santiago", "count": 1},
        {"island_id": "sal", "island": "Sal", "count": 2},
    ]
    assert body["islands_unstated"] == 1
