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
    unstated = [row for row in body["by_establishment_means"] if row["name"] is None]
    assert len(unstated) == 1 and unstated[0]["count"] > 0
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


def _listing(
    name, *, gbif_key, dataset="source-a", means=None, status=None, islands=()
):
    return {
        "dataset_id": dataset,
        "scientific_name": name,
        "gbif_usage_key": gbif_key,
        "kingdom": "Plantae",
        "endemism": "cabo_verde",
        "establishment_means": means,
        "national_status": status,
        "islands": list(islands),
    }


def test_endemic_species_stats_count_every_listing_value_and_island(
    client, monkeypatch
):
    from app import database

    rows = [
        # Two listings disagree on means, status and islands.
        _listing("Taxon alpha", gbif_key=1, means="native", status="NT", islands=["santiago"]),
        _listing(
            "Taxon alpha",
            gbif_key=1,
            dataset="source-b",
            means="introduced",
            status="EN",
            islands=["sal", "santiago"],
        ),
        # States no value for means, status or island.
        _listing("Taxon beta", gbif_key=None),
        # Two listings agree, so each value counts once.
        _listing("Taxon gamma", gbif_key=3, means="native", status="EN", islands=["sal"]),
        _listing("Taxon gamma", gbif_key=3, dataset="source-b", means="native", status="EN", islands=["sal"]),
        # One listing states a value and one states nothing: not a null bucket.
        _listing("Taxon delta", gbif_key=4),
        _listing("Taxon delta", gbif_key=4, dataset="source-b", means="native"),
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

    assert body["total"] == 4
    assert body["listings"] == 7
    assert body["by_kingdom"] == [{"name": "Plantae", "count": 4}]
    assert sorted(body["by_establishment_means"], key=lambda row: row["name"] or "") == [
        {"name": None, "count": 1},
        {"name": "introduced", "count": 1},
        {"name": "native", "count": 3},
    ]
    assert sorted(body["by_national_status"], key=lambda row: row["name"] or "") == [
        {"name": None, "count": 2},
        {"name": "EN", "count": 2},
        {"name": "NT", "count": 1},
    ]
    assert body["by_island"] == [
        {"island_id": "santiago", "island": "Santiago", "count": 1},
        {"island_id": "sal", "island": "Sal", "count": 2},
    ]
    assert body["islands_unstated"] == 2
