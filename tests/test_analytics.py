"""Route tests for the analytics endpoints over the bundled local data."""

from app.data.reference import ISLANDS


def test_timeseries_keeps_monitoring_scopes_apart(client):
    body = client.get(
        "/v1/analytics/timeseries", params={"island": "boa-vista", "type": "nest_count"}
    ).json()
    series = {item["series_id"]: item for item in body["series"]}

    monitored = series["monitored_beaches:boa-vista:nest_count:nests:caretta-caretta:-"]
    assert monitored["spatial_scope"] == "monitored_beaches"
    assert len(monitored["points"]) == 17
    assert monitored["points"][0]["period"] == "2009"
    assert monitored["points"][-1]["period"] == "2025-06/2025-10"
    assert monitored["dataset_ids"] == [
        "turtle-foundation-ar-2022",
        "turtle-foundation-ar-2023",
        "turtle-foundation-ar-2024",
        "turtle-foundation-ar-2025",
    ]

    whole_island = series["island_wide:boa-vista:nest_count:nests:-:-"]
    assert whole_island["spatial_scope"] == "island_wide"
    assert len(whole_island["points"]) == 1
    assert whole_island["points"][0]["value"] == 75998
    assert whole_island["dataset_ids"] == ["taola-lusa-2024"]


def test_timeseries_filters_by_species_period_and_type(client):
    body = client.get(
        "/v1/analytics/timeseries",
        params={
            "island": "boa-vista",
            "species": "Caretta caretta",
            "type": "nest_count",
            "from": 2020,
            "to": 2023,
        },
    ).json()

    assert len(body["series"]) == 1
    points = body["series"][0]["points"]
    assert [point["period"] for point in points] == [
        "2020",
        "2021",
        "2022",
        "2023-06/2023-10",
    ]
    assert points[-1]["dataset_id"] == "turtle-foundation-ar-2023"
    assert body["sources"] == ["turtle-foundation-ar-2022", "turtle-foundation-ar-2023"]
    assert body["retrieved_at"]


def test_timeseries_excludes_source_totals_unless_asked(client):
    params = {"island": "sal", "type": "species_count"}
    without = client.get("/v1/analytics/timeseries", params=params).json()
    with_totals = client.get(
        "/v1/analytics/timeseries", params={**params, "include_totals": "true"}
    ).json()

    assert not any(
        point["is_total"] for item in without["series"] for point in item["points"]
    )
    assert "island_wide:sal:species_count:species:-:total" not in {
        item["series_id"] for item in without["series"]
    }
    assert any(
        point["is_total"] for item in with_totals["series"] for point in item["points"]
    )


def test_species_richness_lists_islands_from_whole_island_totals(client):
    body = client.get("/v1/analytics/species-richness").json()
    by_id = {row["island_id"]: row for row in body["results"]}

    assert len(body["results"]) == 10
    assert by_id["boa-vista"]["island"] == "Boa Vista"
    assert by_id["boa-vista"]["species_count"] == 611
    assert by_id["boa-vista"]["endemic_species_count"] == 96
    assert by_id["boa-vista"]["period"] == "2016"
    assert by_id["boa-vista"]["datasets"] == ["ine-2016"]
    assert body["sources"] == ["ine-2016"]
    assert body["retrieved_at"]


def test_endemism_reports_island_share_and_national_series(client):
    body = client.get("/v1/analytics/endemism").json()
    santiago = {row["period"]: row for row in body["results"] if row["island_id"] == "santiago"}

    latest = santiago["2016"]
    assert latest["species_count"] and latest["endemic_species_count"]
    assert latest["endemic_percent"] == round(
        latest["endemic_species_count"] / latest["species_count"] * 100, 1
    )
    older = santiago["2015"]
    assert older["endemic_species_count"] == 231
    assert older["species_count"] is None
    assert older["endemic_percent"] is None

    national = {(row["dataset_id"], row["period"]): row for row in body["national"]}
    assert national[("ine-2016", "2016")]["species_count"] == 3311
    assert national[("livro-branco-2020", "2015")]["endemic_species_count"] == 587


def test_island_indicators_never_use_country_level_figures(client):
    island_ids = {island.id for island in ISLANDS}
    richness = client.get("/v1/analytics/species-richness").json()
    endemism = client.get("/v1/analytics/endemism").json()

    for row in richness["results"]:
        assert row["island_id"] in island_ids
        assert row["island"] != "Cabo Verde"
        assert row["species_count"] not in {3251, 3309, 3311, 6332}

    for row in endemism["results"]:
        assert row["island_id"] in island_ids
        assert row["island"] != "Cabo Verde"
        assert row["species_count"] not in {3251, 3309, 3311, 6332}
        assert row["endemic_species_count"] not in {540, 553, 587}

    national = {(row["dataset_id"], row["period"]): row for row in endemism["national"]}
    assert national[("ine-2016", "2016")]["species_count"] == 3311
    assert national[("ine-2016", "2016")]["endemic_species_count"] == 553
    assert national[("livro-branco-2020", "2015")]["endemic_species_count"] == 587


def test_conservation_groups_national_statuses_and_indicator(client):
    body = client.get("/v1/analytics/conservation").json()
    by_status = {row["status"]: row for row in body["by_status"]}

    assert by_status["I"]["count"] > by_status["PA"]["count"]
    assert "Indeterminado (I)" in by_status["I"]["labels"]
    assert body["indicators"] == [
        {
            "measurement_id": "livro-branco-2020-006",
            "dataset_id": "livro-branco-2020",
            "indicator": "proportion_threatened",
            "value": 20.0,
            "value_min": None,
            "value_max": None,
            "value_qualifier": "approximate",
            "unit": "percent",
            "period": "1996",
            "coverage": "Cabo Verde",
            "spatial_scope": "national",
            "taxonomic_group": "terrestre",
        }
    ]
    assert "livro-branco-2020" in body["sources"]
    assert "romeiras-2015" in body["sources"]


def test_timeseries_keeps_different_beach_and_island_coverage_apart(client):
    body = client.get(
        "/v1/analytics/timeseries",
        params={"island": "boa-vista", "type": "carcasses_removed"},
    ).json()
    series = {item["series_id"]: item for item in body["series"]}

    assert set(series) == {
        "monitored_beaches:boa-vista:carcasses_removed:individuals:caretta-caretta:-",
        "island_wide:boa-vista:carcasses_removed:individuals:caretta-caretta:-",
    }
    assert series[
        "monitored_beaches:boa-vista:carcasses_removed:individuals:caretta-caretta:-"
    ]["coverage"] == "about 15 km of beach"
    assert series[
        "island_wide:boa-vista:carcasses_removed:individuals:caretta-caretta:-"
    ]["coverage"] == "around 70 kilometres of beach"


def test_seasonality_reports_months_covered_by_each_season(client):
    body = client.get("/v1/analytics/seasonality").json()
    seasons = {row["period"]: row for row in body["seasons"]}

    assert body["sources"] == [
        "turtle-foundation-ar-2023",
        "turtle-foundation-ar-2024",
        "turtle-foundation-ar-2025",
    ]
    assert seasons["2023-06/2023-10"]["months"] == [6, 7, 8, 9, 10]
    assert seasons["2024-05-25/2024-11-16"]["months"] == [5, 6, 7, 8, 9, 10, 11]
    assert seasons["2025-06/2025-10"]["island"] == "Boa Vista"
    assert "nest_count" in seasons["2025-06/2025-10"]["measurement_types"]
    assert body["retrieved_at"]
