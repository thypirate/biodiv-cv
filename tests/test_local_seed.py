"""Tests for the local-data seed in app/data/local.

The seed is generated from the CSVs in data-src/local by
scripts/build_local_seed.py, so these tests guard the properties the build
promises: the files parse into the schemas, provenance is complete, the
controlled vocabulary holds, and ids line up with the reference data.
"""

import json
import re
from pathlib import Path

import pytest

from app.data.reference import ISLANDS, protected_areas
from app.schemas import ChecklistTaxon, LocalDataset, Measurement

LOCAL = Path(__file__).resolve().parent.parent / "app" / "data" / "local"
SRC = Path(__file__).resolve().parent.parent / "data-src" / "local"


def _load(name: str) -> list[dict]:
    return json.loads((LOCAL / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def datasets() -> list[LocalDataset]:
    return [LocalDataset(**row) for row in _load("datasets.json")]


@pytest.fixture(scope="module")
def taxa() -> list[ChecklistTaxon]:
    return [ChecklistTaxon(**row) for row in _load("taxa.json")]


@pytest.fixture(scope="module")
def measurements() -> list[Measurement]:
    return [Measurement(**row) for row in _load("measurements.json")]


def test_every_dataset_states_its_provenance(datasets):
    assert datasets
    for dataset in datasets:
        assert dataset.title and dataset.publisher and dataset.license
        assert dataset.citation, f"{dataset.dataset_id} has no citation"


def test_every_dataset_is_versioned_with_a_changelog(datasets):
    for dataset in datasets:
        assert dataset.version, f"{dataset.dataset_id} has no version"
        parts = dataset.version.split(".")
        assert len(parts) == 3 and all(part.isdigit() for part in parts), dataset.version
        assert dataset.changelog, f"{dataset.dataset_id} has no changelog"
        assert f"## {dataset.version}" in dataset.changelog
        assert (SRC / dataset.dataset_id / "CHANGELOG.md").is_file()
        assert (SRC / dataset.dataset_id / "CHANGELOG.md").read_text(
            encoding="utf-8"
        ).strip() == dataset.changelog


def test_rows_belong_to_a_declared_dataset(datasets, taxa, measurements):
    known = {dataset.dataset_id for dataset in datasets}
    for row in (*taxa, *measurements):
        assert row.dataset_id in known


def test_measurement_types_come_from_the_vocabulary(measurements):
    lines = (SRC / "measurement_types.txt").read_text(encoding="utf-8").splitlines()
    vocabulary = {line.strip() for line in lines if line.strip() and not line.startswith("#")}
    used = {measurement.measurement_type for measurement in measurements}
    assert used <= vocabulary, f"undeclared types: {sorted(used - vocabulary)}"


def test_place_ids_match_the_reference_data(measurements, taxa):
    island_ids = {island.id for island in ISLANDS}
    beaches = json.loads(
        (LOCAL.parent / "beaches.json").read_text(encoding="utf-8")
    )
    location_ids = {row["id"] for row in beaches} | {area.id for area in protected_areas()}

    for measurement in measurements:
        if measurement.island_id:
            assert measurement.island_id in island_ids
        if measurement.location_id:
            assert measurement.location_id in location_ids
    for taxon in taxa:
        for island in taxon.islands:
            assert island in island_ids


def test_measurements_state_scope_and_series(measurements):
    assert all(measurement.spatial_scope for measurement in measurements)
    assert all(measurement.series_id for measurement in measurements)
    scopes = {measurement.spatial_scope for measurement in measurements}
    assert {
        "national",
        "island_wide",
        "monitored_beaches",
        "protected_area",
        "site",
        "marine",
    } <= scopes


def test_measurement_ids_are_unique(measurements):
    ids = [measurement.measurement_id for measurement in measurements]
    assert len(ids) == len(set(ids))


def test_a_repeated_listing_stays_distinguishable(taxa):
    """Decreto-Lei 8/2022 prints Pseudocyphellaria aurata twice, either side of
    a page break. Both rows are kept, so the page has to tell them apart."""
    rows = [(taxon.dataset_id, taxon.verbatim_name, taxon.source_page) for taxon in taxa]
    assert len(rows) == len(set(rows))

    repeated = [
        taxon for taxon in taxa
        if taxon.verbatim_name.startswith("Pseudocyphellaria aurata")
    ]
    assert {taxon.source_page for taxon in repeated} == {11, 12}


def test_measurements_carry_a_value_and_a_period(measurements):
    for measurement in measurements:
        assert measurement.event_date, f"{measurement.measurement_id} has no period"
        has_value = measurement.measurement_value is not None
        has_range = measurement.value_min is not None or measurement.value_max is not None
        assert has_value or has_range, f"{measurement.measurement_id} has no number"


def test_source_totals_are_flagged_so_they_are_not_summed(measurements):
    """INE prints group totals beside their parts; summing both double-counts."""
    totals = [m for m in measurements if m.is_total]
    assert totals, "the INE tables include totals, so some rows should be flagged"
    for measurement in totals:
        assert measurement.measurement_remarks, f"{measurement.measurement_id} is unexplained"

    # The INE rows name the parts they cover, so a consumer can exclude them.
    ine_totals = [m for m in totals if m.dataset_id == "ine-2016"]
    assert ine_totals
    for measurement in ine_totals:
        assert "total of" in measurement.measurement_remarks


def test_known_species_counts_match_the_source(measurements):
    """Spot-check figures printed in INE table 1.2-1 and the Livro Branco."""
    by_id = {m.measurement_id: m for m in measurements}

    national_2016 = [
        m for m in measurements
        if m.dataset_id == "ine-2016"
        and m.measurement_type == "species_count"
        and m.event_date == "2016"
        and m.taxonomic_group == "Total"
        and m.location_label == "Cabo Verde"
    ]
    assert [m.measurement_value for m in national_2016] == [3311]

    assert by_id["livro-branco-2020-003"].measurement_value == 587
    assert by_id["livro-branco-2020-003"].measurement_type == "endemic_species_count"


def test_national_status_keeps_the_decrees_own_categories(taxa):
    listed = [taxon for taxon in taxa if taxon.dataset_id == "decreto-lei-8-2022"]
    assert len(listed) > 900

    codes = {taxon.national_status for taxon in listed if taxon.national_status}
    # R (Raro), I (Indeterminado) and PA (Desaparecido) have no modern IUCN
    # equivalent and must survive the build unmapped.
    assert {"R", "I", "PA"} <= codes

    for taxon in listed:
        assert taxon.legal_protection and taxon.legal_protection.startswith("Decreto-Lei 8/2022")
        if taxon.national_status:
            assert taxon.national_status_label, f"{taxon.verbatim_name} lost its printed category"


def test_national_status_labels_are_well_formed(taxa):
    """Malformed printed labels are repaired; readable source variants stay."""
    for taxon in taxa:
        label = taxon.national_status_label
        if not label or not taxon.national_status:
            continue
        if "(" in label or ")" in label:
            assert re.fullmatch(rf"[^()]+ \({taxon.national_status}\)", label), label
        assert "  " not in label

    labels = {taxon.national_status_label for taxon in taxa if taxon.national_status_label}
    assert "Indeterminado (I)" in labels
    assert "Quase ameaçada (NT)" in labels
    assert not any(bad in label for label in labels for bad in ("CritIco", "amaçadada", "Vulnerable"))


def test_verbatim_names_survive_the_ligature_repair(taxa):
    """The decree's PDF drops the f of fi/fl ligatures; the extractor restores it."""
    names = {taxon.verbatim_name for taxon in taxa}
    assert any(name.startswith("Palicella filamentosa") for name in names)
    assert not any(" ilamentosa" in name or name.startswith("ilamentosa") for name in names)


def test_resolved_keys_never_overwrite_the_verbatim_name(taxa):
    for taxon in taxa:
        assert taxon.verbatim_name
        assert taxon.scientific_name
        if taxon.gbif_match_type == "EXACT":
            assert taxon.gbif_usage_key, f"{taxon.scientific_name} matched but has no key"


def test_corrected_gbif_links_point_to_species(taxa):
    expected = {
        ("romeiras-2015", "Lotus latifolius"): 5356922,
        ("decreto-lei-8-2022", "Tortula fragilis"): 2671326,
        ("decreto-lei-8-2022", "Asplenium aethiopicum subsp. braithwaitei"): 4258161,
        ("decreto-lei-8-2022", "Diplotaxis harra subsp. harra"): 5376411,
        ("decreto-lei-8-2022", "Brachiaria lata ssp. caboverdeana"): 4132962,
        ("romeiras-2015", "Brachiaria lata subsp. caboverdeana"): 4132962,
        ("decreto-lei-8-2022", "Toltecia pusilla"): 7889367,
        ("decreto-lei-8-2022", "Halodromus patellidens"): 6719155,
        ("decreto-lei-8-2022", "Xysticus pigrides"): 2165203,
        ("decreto-lei-8-2022", "Aephnidius madagascariensis"): 7453160,
        ("decreto-lei-8-2022", "Scopula paneliusi subirrorata"): 6119008,
        ("decreto-lei-8-2022", "Geron priapeus"): 5094029,
        ("decreto-lei-8-2022", "Pellenes vanharteni"): 2172428,
        ("decreto-lei-8-2022", "Stercoranoetus harteni"): 6901224,
        ("romeiras-2015", "Centaurium tenuiflorum subsp. viridense"): 5596387,
        ("decreto-lei-8-2022", "Ochrolechia parella f. parella"): 2600212,
        ("romeiras-2015", "Kickxia elegans subsp. elegans"): 8395522,
        ("romeiras-2015", "Diplotaxis vogelii"): 5376413,
        ("decreto-lei-8-2022", "Wesolowskana marginella"): 2177185,
        ("decreto-lei-8-2022", "Eremina myristica"): 11378016,
        ("decreto-lei-8-2022", "Quickia concisa ssp. wollastoni"): 7968141,
        ("decreto-lei-8-2022", "Cheirodes sardous ssp. denticulatus"): 4724366,
        ("decreto-lei-8-2022", "Lobularia canariensis ssp. caboverdeana"): 5373341,
        ("decreto-lei-8-2022", "Toninia toepfferi"): 8703323,
        ("decreto-lei-8-2022", "Peccania synaliza"): 3476789,
        ("decreto-lei-8-2022", "Gymnostomiella erosula"): 7681111,
        ("decreto-lei-8-2022", "Equisetum ramosissimum"): 2687940,
        ("decreto-lei-8-2022", "Periploca chevalieri"): 7437498,
        ("decreto-lei-8-2022", "Cistanche phelypaea"): 7332229,
        ("decreto-lei-8-2022", "Limonium jovibarba"): 4088449,
        ("decreto-lei-8-2022", "Neoscona rufipalpis"): 2158905,
        ("decreto-lei-8-2022", "Pellenes marionis"): 2172429,
        ("decreto-lei-8-2022", "Wesolowskana lymphatica"): 2177190,
        ("decreto-lei-8-2022", "Paidiscura dromedaria"): 2155832,
        ("decreto-lei-8-2022", "Zosis geniculata"): 2142547,
        ("decreto-lei-8-2022", "Cossyphodes wollastonii"): 8480187,
        ("decreto-lei-8-2022", "Amygdalops trivittatus"): 1587635,
        ("decreto-lei-8-2022", "Psyttalia lindbergiana"): 1261967,
        ("decreto-lei-8-2022", "Chioninia vaillantii"): 2464793,
        ("decreto-lei-8-2022", "Chioninia vaillantii vaillantii"): 8840464,
        ("decreto-lei-8-2022", "Chioninia vaillantii xanthotis"): 9216748,
        ("decreto-lei-8-2022", "Ammomanes cinctura"): 7340809,
        ("decreto-lei-8-2022", "Rhytideres mauritanicus"): 7778604,
        ("decreto-lei-8-2022", "Zolotarevskyella strigicollis"): 7816759,
        ("decreto-lei-8-2022", "Melanagromyza lustralis"): 1554273,
    }
    by_key = {(taxon.dataset_id, taxon.scientific_name): taxon for taxon in taxa}
    for key, expected_key in expected.items():
        taxon = by_key[key]
        assert taxon.gbif_usage_key == expected_key
        assert taxon.gbif_match_type in {"EXACT", "FUZZY"}

    assert by_key[("romeiras-2015", "Lotus latifolius")].accepted_name == "Lotus oliveirae A.Chev."
    assert (
        by_key[("decreto-lei-8-2022", "Tortula fragilis")].accepted_name
        == "Syntrichia fragilis (Taylor) Ochyra"
    )


def test_corrected_decree_formatting_and_authorship(taxa):
    by_key = {(taxon.dataset_id, taxon.scientific_name): taxon for taxon in taxa}

    assert by_key[("decreto-lei-8-2022", "Campylomma artemisiae ssp. artemisiae")].authorship == "(Lindberg, 1958)"
    assert by_key[("decreto-lei-8-2022", "Acrosternum insularum")].authorship == "(Lindberg, 1958)"
    assert by_key[("decreto-lei-8-2022", "Acrosternum insularum")].verbatim_name == "Acrosternum insularum (Lindberg, 1958)"
    assert by_key[("decreto-lei-8-2022", "Himatismus dubius")].authorship == "Haag-Rutenberg, 1870"
    assert by_key[("decreto-lei-8-2022", "Phaleria clarkii")].authorship == "Wollaston, 1857"
    assert by_key[("decreto-lei-8-2022", "Pseudolibrus pallidus")].authorship == "(Wollaston, 1867)"
    assert by_key[("decreto-lei-8-2022", "Chioninia vaillantii xanthotis")].authorship == "(Miralles et al., 2010)"
    assert by_key[("decreto-lei-8-2022", "Chioninia vaillantii xanthotis")].verbatim_name == "Chioninia vaillanti xanthotis (Miralles et al., 2010)"
    assert by_key[("decreto-lei-8-2022", "Dinas angustula ssp. angustula")].rank == "subspecies"
    assert by_key[("decreto-lei-8-2022", "Ancistrocerus atlanticus ssp. pseudatlanticus")].authorship == "(Giordani Soika, 1966)"
    assert by_key[("decreto-lei-8-2022", "Ancistrocerus contrarius ssp. contrarius")].authorship == "(Giordani Soika, 1966)"
    assert by_key[("decreto-lei-8-2022", "Periploca chevalieri")].rank == "species"
    assert by_key[("decreto-lei-8-2022", "Chioninia vaillantii vaillantii")].rank == "subspecies"


def test_romeiras_matches_the_figures_the_paper_states(taxa):
    """The paper's abstract gives 78% of 92 taxa as threatened: 29.3% CR,
    41.3% EN, 7.6% VU. Two further taxa are already extinct."""
    rows = [taxon for taxon in taxa if taxon.dataset_id == "romeiras-2015"]
    assessed = [taxon for taxon in rows if taxon.national_status != "EX"]

    assert len(rows) == 94
    assert len(assessed) == 92
    counts = {}
    for taxon in assessed:
        counts[taxon.national_status] = counts.get(taxon.national_status, 0) + 1
    assert counts["CR"] == 27
    assert counts["EN"] == 38
    assert counts["VU"] == 7


def test_the_sea_turtle_law_lists_all_five_species(taxa):
    rows = [taxon for taxon in taxa if taxon.dataset_id == "decreto-legislativo-1-2018"]

    assert {taxon.scientific_name for taxon in rows} == {
        "Chelonia mydas",
        "Dermochelys coriacea",
        "Eretmochelys imbricata",
        "Caretta caretta",
        "Lepidochelys olivacea",
    }
    assert all(taxon.national_status == "VU" for taxon in rows)
    assert all(taxon.vernacular_pt for taxon in rows)


def test_turtle_series_keep_each_report_edition_apart(measurements):
    """Editions revise their own history: the 2022 report raised 2021 by 779
    nests, and later reports give 7 256 for 2019 where it gives 7 232. Each
    edition is its own dataset so the revisions stay visible."""
    nests = {
        (m.dataset_id, m.event_date): m.measurement_value
        for m in measurements
        if m.measurement_type == "nest_count" and m.dataset_id.startswith("turtle-foundation")
    }

    assert nests[("turtle-foundation-ar-2022", "2021")] == 36146
    assert nests[("turtle-foundation-ar-2022", "2019")] == 7232
    assert nests[("turtle-foundation-ar-2022", "2009")] == 1602


def test_every_resolved_name_is_committed(taxa, measurements):
    """The seed must be rebuildable from a fresh clone.

    GBIF resolutions used to live in a gitignored cache, so `--offline` on a
    clean checkout produced a seed with every gbif_usage_key missing — 975
    species links silently gone, exit code 0. They now live in
    data-src/local/gbif_matches.csv, and this fails if a key in the seed has no
    row behind it.
    """
    import csv

    path = SRC / "gbif_matches.csv"
    assert path.exists(), "the committed match table is what makes offline builds complete"

    with path.open(encoding="utf-8") as handle:
        matches = {
            (row["scientific_name"], row["kingdom"]): row for row in csv.DictReader(handle)
        }

    keyed = [taxon for taxon in taxa if taxon.gbif_usage_key]
    assert len(keyed) > 900, "the seed should carry the resolutions it was built with"

    for taxon in keyed:
        row = matches.get((taxon.scientific_name, taxon.kingdom or ""))
        assert row, f"{taxon.scientific_name} has a key in the seed but no row in the table"
        assert int(row["gbif_usage_key"]) == taxon.gbif_usage_key

    for measurement in measurements:
        if measurement.gbif_usage_key:
            assert (measurement.scientific_name, "") in matches


def _write_seed_source(
    root: Path,
    dataset_row: str,
    measurement_csv: str | None = None,
    taxa_csv: str | None = None,
    version: str = "1.0.0",
    changelog: str | None = "# Changelog\n\n## 1.0.0 — 2026-12-25\n\n- First release.\n",
) -> None:
    (root / "measurement_types.txt").write_text("nest_count\n", encoding="utf-8")
    dataset_dir = root / "example"
    dataset_dir.mkdir()
    (dataset_dir / "datasets.csv").write_text(
        "dataset_id,title,publisher,url,type,license,access,citation,version\n"
        f"{dataset_row},{version}\n",
        encoding="utf-8",
    )
    if changelog is not None:
        (dataset_dir / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    if measurement_csv is not None:
        (dataset_dir / "measurements.csv").write_text(measurement_csv, encoding="utf-8")
    if taxa_csv is not None:
        (dataset_dir / "taxa.csv").write_text(taxa_csv, encoding="utf-8")


def test_build_requires_a_version_and_changelog(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        version="",
        changelog=None,
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "example" in error
    assert "version must look like" in error


def test_build_requires_changelog_file(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        changelog=None,
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "missing CHANGELOG.md" in error


def test_build_rejects_a_version_missing_from_the_changelog(
    tmp_path, monkeypatch, capsys
):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        version="1.1.0",
        changelog="# Changelog\n\n## 1.0.0 — 2026-12-25\n\n- First release.\n",
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "1.1.0" in error
    assert "newest CHANGELOG.md entry" in error


def test_build_rejects_a_non_public_dataset(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "restricted,Restricted report,Publisher,,report_extract,CC BY 4.0,"
        "on_request,Citation",
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "restricted" in error
    assert "on_request" in error


def test_build_rejects_unapproved_columns(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        "measurement_id,dataset_id,event_date,latitude,measurement_type,"
        "measurement_value\nm1,example,2024,15.0,nest_count,10\n",
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "latitude" in error
    assert "approved" in error


def test_build_requires_a_citation_for_public_datasets(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,",
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "citation" in error


def test_build_rejects_a_series_mixing_scopes(tmp_path, monkeypatch, capsys):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        measurement_csv=(
            "measurement_id,dataset_id,event_date,measurement_type,measurement_value,"
            "spatial_scope,series_id\n"
            "m1,example,2024,nest_count,10,island_wide,s1\n"
            "m2,example,2025,nest_count,12,monitored_beaches,s1\n"
        ),
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "s1" in error
    assert "series_id" in error


def test_build_rejects_a_country_figure_marked_as_an_island(
    tmp_path, monkeypatch, capsys
):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        measurement_csv=(
            "measurement_id,dataset_id,event_date,island_id,measurement_type,"
            "measurement_value,spatial_scope,coverage,series_id\n"
            "m1,example,2024,boa-vista,nest_count,3311,island_wide,Cabo Verde,s1\n"
        ),
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "Cabo Verde" in error
    assert "country" in error


def test_build_rejects_a_national_figure_with_an_island_id(
    tmp_path, monkeypatch, capsys
):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        measurement_csv=(
            "measurement_id,dataset_id,event_date,island_id,measurement_type,"
            "measurement_value,spatial_scope,coverage,series_id\n"
            "m1,example,2024,boa-vista,nest_count,3311,national,Cabo Verde,s1\n"
        ),
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "national figure" in error
    assert "island_id" in error


def test_build_rejects_beach_location_for_sensitive_species(
    tmp_path, monkeypatch, capsys
):
    from scripts import build_local_seed as seed

    _write_seed_source(
        tmp_path,
        "example,Example,Publisher,,report_extract,CC BY 4.0,public,Citation",
        measurement_csv=(
            "measurement_id,dataset_id,event_date,location_id,scientific_name,"
            "measurement_type,measurement_value\n"
            "m1,example,2024,beach-praia-da-bahia,Caretta caretta,nest_count,10\n"
        ),
        taxa_csv=(
            "dataset_id,verbatim_name,scientific_name,national_status\n"
            "example,Caretta caretta,Caretta caretta,VU\n"
        ),
    )
    monkeypatch.setattr(seed, "SRC", tmp_path)

    with pytest.raises(SystemExit):
        seed.build(offline=True, with_inat=False)

    error = capsys.readouterr().err
    assert "beach-praia-da-bahia" in error
    assert "sensitive species" in error
