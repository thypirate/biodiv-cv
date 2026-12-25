"""Tests for the public dashboard page served at /dashboard.

The page is one static file. It reads two existing API routes: the occurrence
GeoJSON for the map and the country stats panel. Like the homepage, it uses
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
    assert html.count('role="status" aria-live="polite" aria-atomic="true"') == 2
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


def test_dashboard_does_not_call_other_endpoints(client):
    html = client.get("/dashboard").text
    assert "/v1/occurrences?" not in html
    assert "/dashboard" in client.get("/").text
