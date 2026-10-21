from __future__ import annotations

import json
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from app.schemas import ChecklistTaxon, Island, LocalDataset, Measurement, ProtectedArea

DATA_DIR = Path(__file__).resolve().parent

ISLANDS: list[Island] = [
    Island(id="santo-antao", name="Santo Antão", capital="Ribeira Grande", group="Barlavento", area_km2=779.0, highest_point_m=1979, inhabited=True),
    Island(id="sao-vicente", name="São Vicente", capital="Mindelo", group="Barlavento", area_km2=227.0, highest_point_m=725, inhabited=True),
    Island(id="santa-luzia", name="Santa Luzia", capital="", group="Barlavento", area_km2=35.0, highest_point_m=395, inhabited=False),
    Island(id="sao-nicolau", name="São Nicolau", capital="Ribeira Grande", group="Barlavento", area_km2=343.0, highest_point_m=1304, inhabited=True),
    Island(id="sal", name="Sal", capital="Espargos", group="Barlavento", area_km2=216.0, highest_point_m=406, inhabited=True),
    Island(id="boa-vista", name="Boa Vista", capital="Sal Rei", group="Barlavento", area_km2=620.0, highest_point_m=387, inhabited=True),
    Island(id="maio", name="Maio", capital="Vila do Maio", group="Sotavento", area_km2=269.0, highest_point_m=436, inhabited=True),
    Island(id="santiago", name="Santiago", capital="Praia", group="Sotavento", area_km2=991.0, highest_point_m=1394, inhabited=True),
    Island(id="fogo", name="Fogo", capital="São Filipe", group="Sotavento", area_km2=476.0, highest_point_m=2829, inhabited=True),
    Island(id="brava", name="Brava", capital="Nova Sintra", group="Sotavento", area_km2=64.0, highest_point_m=976, inhabited=True),
]


@lru_cache
def protected_areas() -> tuple[ProtectedArea, ...]:
    """Cape Verde's 47 protected areas, from the official INGT dataset.

    Regenerate with `uv run scripts/refresh_protected_areas.py`.
    """
    raw = json.loads((DATA_DIR / "protected_areas.json").read_text(encoding="utf-8"))
    return tuple(ProtectedArea(**row, data_quality="ingt") for row in raw)


INGT_SOURCE = {
    "name": "Rede de Áreas Protegidas de Cabo Verde",
    "publisher": "Instituto Nacional de Gestão do Território (INGT)",
    "published": "2023-06-12",
    "metadata": (
        "https://metadados-ingt.gov.cv/geonetwork/srv/api/records/"
        "09bc0aac-3569-4095-85fe-e2516c2e00a4"
    ),
    "geometry": (
        "https://geoservicos-ingt.gov.cv/geoserver/areas_especiais/ows"
        "?service=WFS&version=1.0.0&request=GetFeature"
        "&typeName=areas_especiais:area_protegida"
        "&outputFormat=application/json&srsName=EPSG:4326"
    ),
}

INGT_NOTE = (
    "Official INGT dataset: all 47 protected areas. "
    "Attributes are served verbatim. Polygon geometry "
    "is not bundled — fetch it from the WFS URL in `source.geometry`."
)

# The 55 sources the beach inventory cites, generated beside beaches.json by
# scripts/refresh_beaches.py from data-src/beaches/beaches.json. Served as-is
# at /v1/beaches so every beach can be traced back to whoever named it.
BEACH_SOURCES: dict[str, dict[str, str]] = json.loads(
    (DATA_DIR / "beach_sources.json").read_text(encoding="utf-8")
)


# --- local data ------------------------------------------------------------
#
# Built from the reviewable CSVs in data-src/local by
# `uv run scripts/build_local_seed.py`. Read-only and bundled, like the
# protected-area seed above: nothing here is fetched at request time.

LOCAL_DIR = DATA_DIR / "local"


@lru_cache
def local_datasets() -> tuple[LocalDataset, ...]:
    """Provenance for every local dataset, surfaced at /v1/sources."""
    raw = json.loads((LOCAL_DIR / "datasets.json").read_text(encoding="utf-8"))
    return tuple(LocalDataset(**row) for row in raw)


@lru_cache
def local_taxa() -> tuple[ChecklistTaxon, ...]:
    """Checklist and legal-list taxa, with national status as printed."""
    raw = json.loads((LOCAL_DIR / "taxa.json").read_text(encoding="utf-8"))
    return tuple(ChecklistTaxon(**row) for row in raw)


@lru_cache
def local_measurements() -> tuple[Measurement, ...]:
    """Aggregate figures from reports and national statistics."""
    raw = json.loads((LOCAL_DIR / "measurements.json").read_text(encoding="utf-8"))
    return tuple(Measurement(**row) for row in raw)


@lru_cache
def national_listings_by_gbif_key() -> dict[int, tuple[ChecklistTaxon, ...]]:
    """GBIF usage key -> every listing of it, for enriching /v1/species.

    A taxon is often named by more than one source: Caretta caretta is in both
    Decreto-Lei 8/2022 and the sea turtle law, and endemic plants are in both
    the decree and the Romeiras assessment. Each listing is kept with its own
    source and category, because they are separate statements that sometimes
    disagree — merging them would invent a verdict no source gave.
    """
    index: dict[int, list[ChecklistTaxon]] = {}
    for taxon in local_taxa():
        if taxon.gbif_usage_key and taxon.national_status:
            index.setdefault(taxon.gbif_usage_key, []).append(taxon)
    return {key: tuple(value) for key, value in index.items()}


def local_retrieved_at(dataset_ids: Iterable[str] | None = None) -> str | None:
    """When the local data in a response was obtained from its sources.

    The bundled seed is not fetched per request, so there is no "now" to
    report: the honest answer is the date each dataset was taken from its
    document, which `datasets.csv` records. For a response drawing on several,
    the most recent wins — that is the age of the freshest thing in it. With no
    datasets named (an empty result page), it falls back to the whole seed.
    """
    wanted = set(dataset_ids) if dataset_ids else None
    dates = [
        dataset.retrieved_at
        for dataset in local_datasets()
        if dataset.retrieved_at and (wanted is None or dataset.dataset_id in wanted)
    ]
    if not dates and wanted:
        dates = [dataset.retrieved_at for dataset in local_datasets() if dataset.retrieved_at]
    return max(dates) if dates else None
