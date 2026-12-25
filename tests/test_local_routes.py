"""Route tests for the local-data endpoints.

These read the bundled seed in app/data/local, so they need no network and no
stubs — except where a species profile is assembled from GBIF.
"""

from app.sources import gbif, wikipedia
from tests.test_normalizers import GBIF_SPECIES


def test_measurements_filter_by_place_species_and_type(client):
    body = client.get(
        "/v1/measurements",
        params={
            "island": "boa-vista",
            "species": "Caretta caretta",
            "type": "nest_count",
            "limit": 100,
        },
    ).json()

    # 2009-2022 from the 2022 report, then one season each from 2023, 2024, 2025.
    assert body["total"] == 17
    assert {row["event_date"][:4] for row in body["results"]} >= {
        "2009", "2019", "2022", "2023", "2024", "2025",
    }
    assert all(row["measurement_unit"] == "nests" for row in body["results"])
    assert "turtle-foundation-ar-2022" in body["sources"]


def test_island_wide_counts_stay_apart_from_monitored_beach_counts(client):
    """TAOLA+ counts the whole island; Turtle Foundation counts its own beaches.
    Mixing them would invent a trend, so each keeps its own dataset and label."""
    body = client.get(
        "/v1/measurements",
        params={"island": "boa-vista", "type": "nest_count", "year": "2023", "limit": 100},
    ).json()
    by_dataset = {row["dataset_id"]: row for row in body["results"]}

    assert by_dataset["taola-lusa-2024"]["measurement_value"] == 75998
    assert by_dataset["turtle-foundation-ar-2023"]["measurement_value"] == 10539
    assert by_dataset["taola-lusa-2024"]["location_label"] == "Boa Vista"
    assert "monitored" in by_dataset["turtle-foundation-ar-2023"]["location_label"]


def test_a_year_matches_the_season_it_starts_in(client):
    """Nesting seasons are intervals ("2025-06/2025-10"), not years."""
    body = client.get("/v1/measurements", params={"year": "2025", "type": "nest_count"}).json()

    assert body["total"] >= 1
    assert all(row["event_date"].startswith("2025") for row in body["results"])


def test_source_totals_are_excluded_unless_asked_for(client):
    """INE prints group totals beside their parts; summing both double-counts."""
    without = client.get(
        "/v1/measurements", params={"type": "species_count", "limit": 500}
    ).json()
    with_totals = client.get(
        "/v1/measurements",
        params={"type": "species_count", "include_totals": "true", "limit": 500},
    ).json()

    assert with_totals["total"] > without["total"]
    assert not any(row["is_total"] for row in without["results"])
    assert any(row["is_total"] for row in with_totals["results"])


def test_measurement_carries_links_to_its_place_and_taxon(client):
    body = client.get(
        "/v1/measurements", params={"species": "Caretta caretta", "type": "nest_count"}
    ).json()
    links = body["results"][0]["_links"]

    assert links["island"]["href"] == "/v1/islands/boa-vista"
    assert links["species"]["href"] == "/v1/species/8894817"
    assert links["dataset"]["href"] == "/v1/sources"


def test_single_measurement_and_404(client):
    listed = client.get("/v1/measurements", params={"limit": 1}).json()["results"][0]
    fetched = client.get(f"/v1/measurements/{listed['measurement_id']}").json()
    assert fetched["measurement_id"] == listed["measurement_id"]

    missing = client.get("/v1/measurements/nope-001")
    assert missing.status_code == 404
    assert "not found" in missing.json()["detail"]


def test_measurement_types_lists_the_vocabulary_in_use(client):
    rows = client.get("/v1/measurements/types").json()
    by_type = {row["measurement_type"]: row for row in rows}

    assert by_type["nest_count"]["units"] == ["nests"]
    assert "ine-2016" in by_type["species_count"]["datasets"]
    assert rows == sorted(rows, key=lambda row: -row["count"])


def test_checklist_filters(client):
    endemic = client.get("/v1/checklist", params={"endemic": "true", "limit": 1}).json()
    assert endemic["total"] > 500
    assert endemic["results"][0]["endemism"]

    plants = client.get(
        "/v1/checklist", params={"kingdom": "Plantae", "status": "CR", "limit": 1}
    ).json()
    assert plants["total"] >= 1
    assert plants["results"][0]["national_status"] == "CR"
    assert plants["results"][0]["kingdom"] == "Plantae"


def test_checklist_search_covers_names_and_common_names(client):
    body = client.get("/v1/checklist", params={"q": "tartaruga"}).json()
    assert "Caretta caretta" in {row["scientific_name"] for row in body["results"]}


def test_checklist_search_matches_the_verbatim_name(client):
    """Wollaston is an author in the name as printed, not in the scientific name."""
    body = client.get(
        "/v1/checklist", params={"q": "Wollaston", "limit": 500}
    ).json()
    assert "Piarus lowei" in {row["scientific_name"] for row in body["results"]}


def test_checklist_search_matches_the_accepted_name(client):
    """The decree prints Neoaliturus (Circulifer) obscurinervis; GBIF's accepted
    name drops the subgenus. A search for the accepted name must find it."""
    body = client.get("/v1/checklist", params={"q": "Neoaliturus obscurinervis"}).json()
    assert [row["scientific_name"] for row in body["results"]] == [
        "Neoaliturus (Circulifer) obscurinervis"
    ]


def test_checklist_keeps_the_national_categories_unmapped(client):
    rows = client.get("/v1/checklist/statuses").json()
    by_status = {row["status"]: row for row in rows}

    # R, I and PA are the decree's own categories, with no IUCN equivalent.
    assert {"R", "I", "PA"} <= set(by_status)
    # The same category is printed several ways ("Indeterminado",
    # "Indeterminado (I)", "Indeterminado(I)"); every spelling is kept as
    # printed rather than normalised, so assert the canonical one is there.
    assert "Indeterminado (I)" in by_status["I"]["labels"]
    assert by_status["PA"]["labels"] == ["Desaparecido (PA)"]
    assert by_status["I"]["count"] > by_status["PA"]["count"]


def test_checklist_paginates(client):
    first = client.get("/v1/checklist", params={"limit": 2}).json()
    second = client.get("/v1/checklist", params={"limit": 2, "offset": 2}).json()

    assert first["end_of_records"] is False
    assert "next" in first["_links"]
    assert {row["verbatim_name"] for row in first["results"]}.isdisjoint(
        {row["verbatim_name"] for row in second["results"]}
    )


def test_local_datasets_are_registered_as_sources(client):
    sources = {row["key"]: row for row in client.get("/v1/sources").json()}

    assert "decreto-lei-8-2022" in sources
    assert sources["decreto-lei-8-2022"]["used_for"] == ["/v1/checklist (1041 taxa)"]
    assert sources["romeiras-2015"]["used_for"] == ["/v1/checklist (94 taxa)"]
    assert sources["ine-2016"]["license"]
    assert sources["turtle-foundation-ar-2025"]["url"].endswith(".pdf")


def test_source_detail_exposes_dataset_version_and_changelog(client):
    body = client.get("/v1/sources/decreto-lei-8-2022").json()
    assert body["version"] == "1.0.0"
    assert "## 1.0.0" in body["changelog"]
    assert "1041 taxa" in body["changelog"]
    assert client.get("/v1/sources/gbif").json()["version"] is None


def test_local_dataset_detail_returns_full_provenance(client):
    body = client.get("/v1/sources/decreto-lei-8-2022").json()

    assert body["key"] == "decreto-lei-8-2022"
    assert body["publisher"] == "Governo de Cabo Verde (Boletim Oficial, I Série nº 36)"
    assert body["citation"].startswith("Decreto-Lei nº 8/2022")
    assert body["temporal_coverage"] == "2022"
    assert body["notes"]
    assert body["type"] == "legal_list"
    assert body["access"] == "public"
    assert body["retrieved_at"] == "2026-10-16"
    assert body["used_for"] == ["/v1/checklist (1041 taxa)"]


def test_sources_list_exposes_citation_and_coverage(client):
    sources = {row["key"]: row for row in client.get("/v1/sources").json()}
    local = sources["romeiras-2015"]

    assert local["publisher"] == "Botanical Journal of the Linnean Society"
    assert local["citation"].startswith("Romeiras, M.M.")
    assert local["temporal_coverage"] == "1996/2015"
    assert local["notes"]
    assert sources["gbif"]["publisher"]


def test_upstream_source_detail_returns_known_provenance(client):
    body = client.get("/v1/sources/gbif").json()

    assert body["key"] == "gbif"
    assert body["publisher"] == "Global Biodiversity Information Facility"
    assert body["citation"] is None
    assert body["temporal_coverage"] is None
    assert client.get("/v1/sources/gbif/coverage").json() == {
        "key": "gbif",
        "temporal_coverage": None,
    }


def test_source_citation_and_coverage_routes(client):
    citation = client.get("/v1/sources/ine-2016/citation").json()
    coverage = client.get("/v1/sources/ine-2016/coverage").json()

    assert citation["key"] == "ine-2016"
    assert citation["citation"].startswith("Instituto Nacional de Estatística")
    assert coverage == {"key": "ine-2016", "temporal_coverage": "2005/2016"}


def test_unknown_source_returns_404(client):
    assert client.get("/v1/sources/not-a-source").status_code == 404
    assert client.get("/v1/sources/not-a-source/citation").status_code == 404
    assert client.get("/v1/sources/not-a-source/coverage").status_code == 404


def test_species_detail_carries_the_national_listing(client, monkeypatch):
    """Caretta caretta is listed in Annex II of Decreto-Lei 8/2022 as VU, while
    GBIF's global IUCN category is different — both must be served, unmerged."""

    async def detail(key):
        return GBIF_SPECIES

    async def names(key):
        return []

    async def iucn(key):
        from app.schemas import ConservationStatus

        return ConservationStatus(category="LEAST_CONCERN", code="LC")

    async def count(taxon_key=None):
        return 42

    async def summary(name):
        return None

    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", names)
    monkeypatch.setattr(gbif, "iucn_category", iucn)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(wikipedia, "summary", summary)

    body = client.get("/v1/species/8894817").json()
    listings = {row["dataset_id"]: row for row in body["national_protection"]}

    # Two sources name this turtle, and both are served rather than merged.
    assert listings["decreto-lei-8-2022"]["status"] == "VU"
    assert listings["decreto-lei-8-2022"]["status_label"] == "Vulnerável (VU)"
    assert listings["decreto-lei-8-2022"]["legal_protection"] == "Decreto-Lei 8/2022, Anexo II"
    assert listings["decreto-legislativo-1-2018"]["legal_protection"].startswith(
        "Decreto-Legislativo 1/2018"
    )
    # The global assessment stays separate and is not overwritten.
    assert body["conservation"]["code"] == "LC"


def test_species_without_a_national_listing_says_nothing(client, monkeypatch):
    async def detail(key):
        return GBIF_SPECIES

    async def nothing(*_args, **_kwargs):
        return None

    async def count(taxon_key=None):
        return 0

    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", nothing)
    monkeypatch.setattr(gbif, "iucn_category", nothing)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(wikipedia, "summary", nothing)

    body = client.get("/v1/species/99999999").json()
    assert body["national_protection"] == []


def test_disagreeing_sources_are_both_served(client, monkeypatch):
    """Asparagus squarrosus is 'Risco Baixo (LR)' in Decreto-Lei 8/2022 and NT
    in the 2015 assessment, which also records LR as the earlier category. The
    API serves both statements; picking one would invent a verdict."""

    async def detail(key):
        return {"key": key, "scientificName": "Asparagus squarrosus J.A.Schmidt"}

    async def nothing(*_args, **_kwargs):
        return None

    async def count(taxon_key=None):
        return 0

    monkeypatch.setattr(gbif, "species_detail", detail)
    monkeypatch.setattr(gbif, "vernacular_names", nothing)
    monkeypatch.setattr(gbif, "iucn_category", nothing)
    monkeypatch.setattr(gbif, "occurrence_count", count)
    monkeypatch.setattr(wikipedia, "summary", nothing)

    listed = client.get("/v1/checklist", params={"q": "Asparagus squarrosus"}).json()["results"]
    by_dataset = {row["dataset_id"]: row for row in listed}

    assert by_dataset["decreto-lei-8-2022"]["national_status"] == "LR"
    assert by_dataset["romeiras-2015"]["national_status"] == "NT"
    assert by_dataset["romeiras-2015"]["previous_status"] == "LR"


def test_assessment_criteria_are_kept(client):
    body = client.get(
        "/v1/checklist", params={"dataset": "romeiras-2015", "status": "CR", "limit": 100}
    ).json()

    assert body["total"] == 27  # 29.3% of the 92 assessed taxa, as the paper states
    assert any(row["status_criteria"] for row in body["results"])
    assert all(row["endemism"] == "cabo_verde" for row in body["results"])


def test_retrieved_at_reports_when_the_data_was_obtained(client):
    """Not the request time — a client already knows that. For bundled data it
    is the date the source document was read, which datasets.csv records."""
    everything = client.get("/v1/measurements", params={"limit": 1}).json()
    one_source = client.get(
        "/v1/measurements", params={"dataset": "ine-2016", "limit": 1}
    ).json()

    assert everything["retrieved_at"], "a paginated response must say how old its data is"
    assert one_source["retrieved_at"] == "2026-10-16"
    # Across datasets the freshest wins, so it is never older than any one of them.
    assert everything["retrieved_at"] >= one_source["retrieved_at"]


def test_an_empty_page_still_says_how_old_the_seed_is(client):
    body = client.get("/v1/checklist", params={"q": "zzzz-no-such-taxon"}).json()

    assert body["total"] == 0
    assert body["retrieved_at"], "an empty result is still an answer from dated data"
