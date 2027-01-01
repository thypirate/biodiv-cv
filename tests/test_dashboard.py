"""Tests for the public dashboard page served at /dashboard.

The page is one static file. It reads the occurrence GeoJSON for the map, the
country stats, and, for a search, the records of one species. Like the homepage, it uses
textContent and DOM nodes for upstream values so a species name cannot inject
markup.
"""


def test_homepage_links_to_the_dashboard(client):
    html = client.get("/").text
    assert '<a href="/dashboard">Open the biodiversity dashboard</a>' in html


def test_dashboard_serves_map_and_stats_page(client):
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text

    assert 'src="https://unpkg.com/maplibre-gl@5.24.2/dist/maplibre-gl.js"' in html
    assert 'href="https://unpkg.com/maplibre-gl@5.24.2/dist/maplibre-gl.css"' in html
    assert 'fetch("/v1/occurrences/geojson?limit=300")' in html
    assert 'fetch("/v1/occurrences/stats")' in html
    assert "/v1/species/" in html
    assert "/v1/sources" in html
    assert "©" in html and "OpenStreetMap" in html


def test_dashboard_has_named_regions_and_live_status(client):
    html = client.get("/dashboard").text
    assert 'id="map" role="region" aria-label="Map of occurrence records in Cape Verde"' in html
    assert '<section class="panel" aria-labelledby="stats-heading">' in html
    assert '<nav aria-label="Site">' in html
    assert html.count('role="status" aria-live="polite" aria-atomic="true"') == 3
    assert ":focus-visible { outline:" in html


def test_dashboard_escapes_upstream_values_with_text_content(client):
    html = client.get("/dashboard").text
    assert "innerHTML" not in html
    assert "title.textContent = properties.scientific_name" in html
    assert 'link.textContent = "Source record";' in html
    assert "row.textContent = line;" in html
    assert "label.textContent = labelFor(row);" in html
    assert "/^https:\\/\\//.test(properties.url)" in html


def test_dashboard_reports_when_stats_or_map_fail(client):
    html = client.get("/dashboard").text
    assert "Country statistics could not be loaded." in html
    assert "The map records could not be loaded." in html
    assert "The map library could not load. The country statistics still work." in html
    assert "Records without coordinates are not mapped." in html
    assert html.index('typeof maplibregl === "undefined"') < html.index(
        'fetch("/v1/occurrences/geojson?limit=300")'
    )
    assert 'statsRetry.hidden = false;' in html
    assert 'mapRetry.hidden = false;' in html
    assert 'statsRetry.addEventListener("click", loadStats);' in html
    assert 'mapRetry.addEventListener("click", loadMap);' in html


def test_dashboard_stats_panel_reads_the_given_fields(client):
    html = client.get("/dashboard").text
    assert "body.gbif_occurrences" in html
    assert "body.inaturalist_observations" in html
    assert "body.by_kingdom" in html
    assert "body.by_basis_of_record" in html
    assert "body.top_years" in html
    assert "body.unavailable_sources" in html
    assert 'body.inaturalist_observations == null' in html
    assert '"Unavailable"' in html


def test_dashboard_search_reads_existing_routes(client):
    html = client.get("/dashboard").text
    assert '<form id="search-form" role="search">' in html
    assert '<label for="q">' in html
    assert "/v1/species/resolve?name=${encoded}" in html
    assert "/v1/checklist?q=${encoded}&limit=50" in html
    assert "/v1/occurrences?taxon_key=${species.key}&limit=${PAGE_SIZE}&offset=${species.offset}" in html
    assert 'new URLSearchParams(location.search).get("q")' in html
    assert 'addEventListener("popstate"' in html


def test_dashboard_limits_how_much_it_loads_by_itself(client):
    """The records route allows 20 requests a minute."""
    html = client.get("/dashboard").text
    assert "const PAGE_SIZE = 300;" in html
    assert "const AUTO_LOAD = 1200;" in html
    assert 'id="load-more"' in html


def test_dashboard_explains_a_search_that_finds_nothing_or_fails(client):
    html = client.get("/dashboard").text
    assert "No species found." in html
    assert "Too many requests. Wait a minute, then try again." in html
    assert "could not all be loaded." in html
    assert "A search does not change these numbers." in html


def test_dashboard_shows_only_photos_that_it_can_credit(client):
    html = client.get("/dashboard").text
    assert "if (!license || !photo.creator || !/^https:\\/\\//.test(photo.url)) return [];" in html
    assert "caption.append(`${photo.creator}, `, httpsLink(photo.license.url, photo.license.name));" in html
    assert 'image.loading = "lazy";' in html


def test_dashboard_follows_synonyms_and_skips_genus_rows(client):
    for path in ("/dashboard", "/"):
        html = client.get(path).text
        assert 'item.gbif_usage_key && item.rank !== "genus"' in html
        assert ".accepted_key)}`" in html
        assert "is a synonym of" in html


def test_dashboard_loads_one_page_at_a_time(client):
    """A double click on the button used to skip 300 records."""
    html = client.get("/dashboard").text
    assert "if (species.loading) return;" in html
    assert "if (current.loading) return;" in html


def test_dashboard_lists_records_without_the_map(client):
    html = client.get("/dashboard").text
    assert "This browser could not start the map." in html
    assert "await drawPoints(species.features" not in html[html.index("async function loadRecords"):]


def test_dashboard_adds_the_map_layer_once(client):
    """Waiting for `load` on each search left the map on the old records."""
    html = client.get("/dashboard").text
    assert "map.loaded()" not in html
    assert html.count("map.addLayer(") == 1
