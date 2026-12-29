import asyncio

from app.sources import gbif


def _capture_query(monkeypatch, query):
    seen = {}

    async def fake_get_json(url, *, params=None, source="upstream"):
        seen.update(url=url, params=params or {}, source=source)
        return {"count": 0, "results": [], "facets": []}

    monkeypatch.setattr(gbif, "get_json", fake_get_json)
    asyncio.run(query())

    assert seen["url"].endswith("/occurrence/search")
    assert seen["source"] == "GBIF"
    assert seen["params"]["country"] == "CV"
    assert seen["params"].get("occurrenceStatus") == "PRESENT"
    return seen["params"]


def test_search_occurrences_requires_present(monkeypatch):
    params = _capture_query(
        monkeypatch,
        lambda: gbif.search_occurrences(taxon_key=123),
    )
    assert params["taxonKey"] == 123


def test_occurrence_count_requires_present(monkeypatch):
    params = _capture_query(
        monkeypatch,
        lambda: gbif.occurrence_count(island="Sal"),
    )
    assert params["island"] == "Sal"
    assert params["limit"] == 0


def test_facets_requires_present(monkeypatch):
    params = _capture_query(
        monkeypatch,
        lambda: gbif.facets(["year"]),
    )
    assert params["facet"] == ["year"]


def test_top_species_requires_present(monkeypatch):
    params = _capture_query(
        monkeypatch,
        lambda: gbif.top_species(5, island="Sal"),
    )
    assert params["island"] == "Sal"
    assert params["facet"] == "speciesKey"
    assert params["facetLimit"] == 5
