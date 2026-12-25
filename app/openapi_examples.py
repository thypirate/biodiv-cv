"""Example responses shown in /docs and /openapi.json.

They use real taxa from the bundled data so the shapes are easy to read.
"""


def ok_example(example: object) -> dict:
    """Route `responses` value that adds an example beside the 200 schema."""
    return {200: {"content": {"application/json": {"example": example}}}}


CHECKLIST_PAGE_EXAMPLE = {
    "_links": {
        "self": {
            "href": "/v1/checklist?q=Asparagus+squarrosus&limit=50&offset=0",
            "title": "This page",
        },
        "first": {
            "href": "/v1/checklist?q=Asparagus+squarrosus&limit=50&offset=0",
            "title": "First page",
        },
    },
    "total": 1,
    "limit": 50,
    "offset": 0,
    "end_of_records": True,
    "results": [
        {
            "_links": {
                "dataset": {"href": "/v1/sources", "title": "Provenance of every source"},
                "species": {"href": "/v1/species/2768857", "title": "Species profile"},
                "conservation": {
                    "href": "/v1/species/2768857/conservation",
                    "title": "Global IUCN Red List status",
                },
                "occurrences": {
                    "href": "/v1/occurrences?taxon_key=2768857",
                    "title": "Records of this taxon in Cape Verde",
                },
            },
            "dataset_id": "decreto-lei-8-2022",
            "verbatim_name": "Asparagus squarrosus J. A. Schmidt",
            "scientific_name": "Asparagus squarrosus",
            "authorship": "J. A. Schmidt",
            "rank": "species",
            "kingdom": "Plantae",
            "family": "Asparagaceae",
            "vernacular_pt": "Espargo",
            "vernacular_kea": None,
            "islands": [],
            "establishment_means": None,
            "endemism": "cabo_verde",
            "national_status": "LR",
            "national_status_label": "Risco Baixo (LR)",
            "national_status_source": "decreto-lei-8-2022",
            "status_criteria": None,
            "previous_status": None,
            "legal_protection": "Decreto-Lei 8/2022, Anexo I",
            "gbif_usage_key": 2768857,
            "gbif_match_type": "EXACT",
            "gbif_confidence": 99,
            "accepted_name": "Asparagus squarrosus J.A.Schmidt",
            "inat_taxon_id": None,
            "source_section": "Anexo I, Espermatófitas",
            "source_page": 18,
        },
    ],
    "sources": ["decreto-lei-8-2022"],
    "retrieved_at": "2026-10-19",
}

SPECIES_DETAIL_EXAMPLE = {
    "_links": {
        "self": {"href": "/v1/species/2768857", "title": "Full species profile"},
        "conservation": {
            "href": "/v1/species/2768857/conservation",
            "title": "IUCN Red List status",
        },
        "occurrences": {
            "href": "/v1/occurrences?taxon_key=2768857",
            "title": "Records of this taxon in Cape Verde",
        },
        "gbif": {
            "href": "https://www.gbif.org/species/2768857",
            "title": "GBIF species page",
        },
        "observations": {
            "href": "/v1/observations?scientific_name=Asparagus+squarrosus",
            "title": "Community observations",
        },
        "measurements": {
            "href": "/v1/measurements?species=Asparagus+squarrosus",
            "title": "Figures reported for this taxon in Cape Verde",
        },
    },
    "gbif_key": 2768857,
    "scientific_name": "Asparagus squarrosus J.A.Schmidt",
    "canonical_name": "Asparagus squarrosus",
    "authorship": "J.A.Schmidt",
    "rank": "SPECIES",
    "taxonomic_status": "ACCEPTED",
    "synonym": False,
    "vernacular_names": ["Espargo"],
    "taxonomy": {
        "kingdom": "Plantae",
        "phylum": "Tracheophyta",
        "class": "Liliopsida",
        "order": "Asparagales",
        "family": "Asparagaceae",
        "genus": "Asparagus",
    },
    "conservation": None,
    "national_protection": [
        {
            "status": "LR",
            "status_criteria": None,
            "status_label": "Risco Baixo (LR)",
            "legal_protection": "Decreto-Lei 8/2022, Anexo I",
            "endemism": "cabo_verde",
            "verbatim_name": "Asparagus squarrosus J. A. Schmidt",
            "dataset_id": "decreto-lei-8-2022",
            "source": "local checklist (see /v1/sources)",
        },
    ],
    "summary": None,
    "occurrence_count_cv": 12,
    "gbif_url": "https://www.gbif.org/species/2768857",
}

SPECIES_TOP_EXAMPLE = {
    "results": [SPECIES_DETAIL_EXAMPLE],
    "unavailable": [2481519],
}

OBSERVATIONS_PAGE_EXAMPLE = {
    "_links": {
        "self": {"href": "/v1/observations?limit=20&offset=0", "title": "This page"},
        "first": {"href": "/v1/observations?limit=20&offset=0", "title": "First page"},
        "next": {"href": "/v1/observations?limit=20&offset=20", "title": "Next page"},
    },
    "total": 3940,
    "limit": 20,
    "offset": 0,
    "end_of_records": False,
    "results": [
        {
            "_links": {
                "source_record": {
                    "href": "https://www.inaturalist.org/observations/394083334",
                    "title": "Original record on inaturalist",
                },
                "species": {
                    "href": "/v1/species/resolve?name=Junonia+oenone",
                    "title": "Resolve this name to a species",
                },
            },
            "id": "394083334",
            "source": "inaturalist",
            "scientific_name": "Junonia oenone",
            "vernacular_name": "Blue-spot Pansy",
            "gbif_species_key": None,
            "event_date": "2026-08-23T11:49:46-01:00",
            "year": 2026,
            "coordinates": {
                "latitude": 14.917,
                "longitude": -23.604,
                "uncertainty_m": 3.0,
            },
            "locality": "Ribeira Grande de Santiago, CV",
            "basis_of_record": "HUMAN_OBSERVATION",
            "dataset": "iNaturalist (research)",
            "dataset_key": "inaturalist",
            "iconic_taxon": "Insecta",
            "recorded_by": "lasselehmann",
            "license": "cc-by-nc",
            "media": ["https://example.test/photos/1/medium.jpg"],
            "url": "https://www.inaturalist.org/observations/394083334",
            "taxonomy": {
                "kingdom": None,
                "phylum": None,
                "class": None,
                "order": None,
                "family": None,
                "genus": None,
            },
        }
    ],
    "sources": ["inaturalist"],
    "retrieved_at": "2026-08-23T12:00:00Z",
}

SPECIES_SEARCH_PAGE_EXAMPLE = {
    "_links": {
        "self": {
            "href": "/v1/species/search?q=Asparagus&limit=1&offset=0",
            "title": "This page",
        },
        "first": {
            "href": "/v1/species/search?q=Asparagus&limit=1&offset=0",
            "title": "First page",
        },
        "next": {
            "href": "/v1/species/search?q=Asparagus&limit=1&offset=1",
            "title": "Next page",
        },
    },
    "total": 388,
    "limit": 1,
    "offset": 0,
    "end_of_records": False,
    "results": [
        {
            "_links": {
                "self": {"href": "/v1/species/9527393", "title": "Full species profile"},
                "conservation": {
                    "href": "/v1/species/9527393/conservation",
                    "title": "IUCN Red List status",
                },
                "occurrences": {
                    "href": "/v1/occurrences?taxon_key=9527393",
                    "title": "Records of this taxon in Cape Verde",
                },
                "gbif": {
                    "href": "https://www.gbif.org/species/9527393",
                    "title": "GBIF species page",
                },
                "observations": {
                    "href": "/v1/observations?scientific_name=Asparagus",
                    "title": "Community observations",
                },
                "measurements": {
                    "href": "/v1/measurements?species=Asparagus",
                    "title": "Figures reported for this taxon in Cape Verde",
                },
            },
            "gbif_key": 9527393,
            "scientific_name": "Asparagus Tourn. ex L.",
            "canonical_name": "Asparagus",
            "authorship": "Tourn. ex L.",
            "rank": "GENUS",
            "taxonomic_status": "ACCEPTED",
            "synonym": False,
            "vernacular_names": ["Espargos", "Asparagus"],
            "taxonomy": {
                "kingdom": "Plantae",
                "phylum": "Tracheophyta",
                "class": "Liliopsida",
                "order": "Asparagales",
                "family": "Asparagaceae",
                "genus": "Asparagus",
            },
        }
    ],
    "sources": ["gbif"],
    "retrieved_at": "2026-12-25T01:05:42Z",
}

CHECKLIST_STATUSES_EXAMPLE = [
    {
        "status": "I",
        "labels": ["Indeterminado", "Indeterminado (I)", "indeterminado (I)"],
        "count": 160,
        "endemic": 63,
    },
    {
        "status": "EN",
        "labels": ["EN", "Em Perigo (EN)", "Em perigo (EN)"],
        "count": 148,
        "endemic": 99,
    },
]
