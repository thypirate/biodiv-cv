"""Normalisers are the part of this API that is genuinely ours, so they are
tested against captured upstream payload shapes rather than live calls."""

from app.sources import gbif, inaturalist

GBIF_OCCURRENCE = {
    "key": 5938415534,
    "scientificName": "Spoladea recurvalis (Fabricius, 1775)",
    "speciesKey": 1234,
    "eventDate": "2026-01-01",
    "year": 2026,
    "decimalLatitude": 16.9,
    "decimalLongitude": -25.0,
    "coordinateUncertaintyInMeters": 30.0,
    "locality": "Santo Antão",
    "basisOfRecord": "HUMAN_OBSERVATION",
    "datasetKey": "50c9509d-22c7-4a22-a47d-8c48425ef4a7",
    "datasetName": "iNaturalist research-grade observations",
    "recordedBy": "someone",
    "license": "http://creativecommons.org/licenses/by-nc/4.0/legalcode",
    "kingdom": "Animalia",
    "class": "Insecta",
    "extensions": {
        "http://rs.gbif.org/terms/1.0/Multimedia": [
            {"http://purl.org/dc/terms/identifier": "https://example.test/photo.jpg"}
        ]
    },
}

GBIF_SPECIES = {
    "key": 2481518,
    "nubKey": 2481518,
    "scientificName": "Calonectris edwardsii (Oustalet, 1883)",
    "canonicalName": "Calonectris edwardsii",
    "authorship": "(Oustalet, 1883)",
    "rank": "SPECIES",
    "taxonomicStatus": "ACCEPTED",
    "synonym": False,
    "kingdom": "Animalia",
    "class": "Aves",
    "family": "Procellariidae",
    "vernacularNames": [
        {"vernacularName": "Cape Verde Shearwater", "language": "eng"},
        {"vernacularName": "cagarra-de-cabo-verde", "language": "por"},
        {"vernacularName": "オオミズナギドリ", "language": "jpn"},
    ],
}

INAT_OBSERVATION = {
    "id": 394083334,
    "observed_on": "2026-08-23",
    "time_observed_at": "2026-08-23T11:49:46-01:00",
    "place_guess": "Ribeira Grande de Santiago, CV",
    "quality_grade": "research",
    "uri": "https://www.inaturalist.org/observations/394083334",
    "license_code": "cc-by-nc",
    "positional_accuracy": 3,
    "geojson": {"type": "Point", "coordinates": [-23.604, 14.917]},
    "user": {"login": "lasselehmann"},
    "taxon": {
        "name": "Junonia oenone",
        "preferred_common_name": "Blue-spot Pansy",
        "iconic_taxon_name": "Insecta",
    },
    "photos": [{"url": "https://example.test/photos/1/square.jpg"}],
}


def test_gbif_occurrence_normalises():
    occ = gbif.to_occurrence(GBIF_OCCURRENCE)
    assert occ.source == "gbif"
    assert occ.id == "5938415534"
    assert occ.coordinates.latitude == 16.9
    assert occ.coordinates.longitude == -25.0
    assert occ.dataset == "iNaturalist research-grade observations"
    assert occ.dataset_key == "50c9509d-22c7-4a22-a47d-8c48425ef4a7"
    assert occ.media == ["https://example.test/photo.jpg"]
    assert occ.taxonomy.class_ == "Insecta"
    assert occ.url.endswith("/5938415534")


def test_gbif_occurrence_without_coordinates():
    occ = gbif.to_occurrence({"key": 1, "scientificName": "X"})
    assert occ.coordinates is None
    assert occ.media == []


def test_gbif_occurrence_photos_keep_their_credits():
    photo = {
        "type": "StillImage",
        "identifier": "https://example.test/1.jpg",
        "creator": "A. Silva",
        "rightsHolder": "Someone else",
        "license": "http://creativecommons.org/licenses/by-nc/4.0/",
        "references": "https://example.test/photos/1",
    }
    occ = gbif.to_occurrence(
        {
            "key": 1,
            "media": [
                photo,
                {"type": "Sound", "identifier": "https://example.test/2.mp3"},
                {"type": "StillImage", "license": "no address"},
                {"type": "StillImage", "identifier": "https://example.test/3.jpg", "rightsHolder": "Museum"},
            ],
        }
    )
    assert [p.model_dump() for p in occ.photos] == [
        {
            "url": "https://example.test/1.jpg",
            "creator": "A. Silva",
            "license": "http://creativecommons.org/licenses/by-nc/4.0/",
            "page": "https://example.test/photos/1",
        },
        {"url": "https://example.test/3.jpg", "creator": "Museum", "license": None, "page": None},
    ]
    assert len(occ.media) == 3  # unchanged: every media address, sounds included


def test_gbif_occurrence_has_at_most_five_photos():
    media = [{"type": "StillImage", "identifier": f"https://example.test/{n}.jpg"} for n in range(7)]
    assert len(gbif.to_occurrence({"key": 1, "media": media}).photos) == 5
    assert gbif.to_occurrence({"key": 1}).photos == []


def test_gbif_species_prefers_portuguese_then_english():
    species = gbif.to_species(GBIF_SPECIES)
    assert species.gbif_key == 2481518
    assert species.vernacular_names[:2] == ["cagarra-de-cabo-verde", "Cape Verde Shearwater"]
    assert "オオミズナギドリ" not in species.vernacular_names
    assert species.taxonomy.class_ == "Aves"


def test_gbif_synonym_states_its_accepted_name():
    """GBIF answers `synonym: null` here, with the status SYNONYM."""
    species = gbif.to_species(
        {
            "key": 8327411,
            "scientificName": "Puffinus edwardsii Oustalet, 1883",
            "taxonomicStatus": "SYNONYM",
            "acceptedKey": 2481518,
            "accepted": "Calonectris edwardsii (Oustalet, 1883)",
        }
    )
    assert species.synonym is True
    assert species.accepted_key == 2481518
    assert species.accepted_name == "Calonectris edwardsii (Oustalet, 1883)"


def test_gbif_accepted_species_has_no_accepted_key():
    species = gbif.to_species(GBIF_SPECIES)
    assert species.synonym is False
    assert species.accepted_key is None


def test_gbif_name_match_exposes_confidence_and_rank():
    exact = gbif.to_name_match(
        "Caretta caretta",
        {
            "usageKey": 8894817,
            "matchType": "EXACT",
            "confidence": 99,
            "rank": "SPECIES",
            "scientificName": "Caretta caretta (Linnaeus, 1758)",
            "status": "ACCEPTED",
        },
    )
    assert exact.confirmed_species is True
    assert exact.confidence == 99
    assert exact.taxon_key == 8894817

    higher = gbif.to_name_match(
        "Lotus latifolius",
        {
            "usageKey": 2965320,
            "matchType": "HIGHERRANK",
            "confidence": 94,
            "rank": "GENUS",
            "scientificName": "Lotus L.",
        },
    )
    assert higher.confirmed_species is False
    assert higher.match_type == "HIGHERRANK"


def test_inat_observation_normalises():
    occ = inaturalist.to_occurrence(INAT_OBSERVATION)
    assert occ.source == "inaturalist"
    assert occ.vernacular_name == "Blue-spot Pansy"
    assert occ.coordinates.latitude == 14.917  # geojson is lon,lat — must not be swapped
    assert occ.coordinates.longitude == -23.604
    assert occ.year == 2026
    assert occ.iconic_taxon == "Insecta"
    assert occ.taxonomy.kingdom is None  # iconic taxon is not a kingdom
    assert occ.media == ["https://example.test/photos/1/medium.jpg"]
