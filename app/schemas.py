from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Link(BaseModel):
    href: str
    title: str | None = None


class Linked(BaseModel):

    links: dict[str, Link] = Field(default_factory=dict, alias="_links")

    model_config = {"populate_by_name": True}


class Page(Linked, Generic[T]):
    total: int | None = Field(None, description="Total matches upstream, when known")
    limit: int
    offset: int
    end_of_records: bool = False
    results: list[T]
    sources: list[str] = Field(default_factory=list, description="Upstream datasets used")
    retrieved_at: str | None = Field(
        None,
        description=(
            "When this data was obtained, not when you asked for it: the upstream fetch "
            "for live data — unchanged when the answer came from cache, so it shows how "
            "old the data is — or the date the source document was read for bundled data."
        ),
    )

class Taxonomy(BaseModel):
    kingdom: str | None = None
    phylum: str | None = None
    class_: str | None = Field(None, alias="class")
    order: str | None = None
    family: str | None = None
    genus: str | None = None

    model_config = {"populate_by_name": True}


class  Species(Linked):
    gbif_key: int | None = None
    scientific_name: str
    canonical_name: str | None = None
    authorship: str | None = None
    rank: str | None = None
    taxonomic_status: str | None = None
    synonym: bool = False
    accepted_key: int | None = Field(
        None, description="GBIF key of the accepted name, when this name is a synonym"
    )
    accepted_name: str | None = Field(
        None, description="The accepted name, with its authorship, when this name is a synonym"
    )
    vernacular_names: list[str] = Field(default_factory=list)
    taxonomy: Taxonomy = Field(default_factory=Taxonomy)


class ConservationStatus(BaseModel):
    category: str | None = Field(None, description="IUCN category name, e.g. LEAST_CONCERN")
    code: str | None = Field(None, description="IUCN code, e.g. LC")
    iucn_taxon_id: str | None = None
    source: str = "GBIF / IUCN Red List"


class SpeciesSummary(BaseModel):
    title: str | None = None
    description: str | None = None
    extract: str | None = None
    url: str | None = None
    thumbnail: str | None = None
    source: str = "Wikipedia (CC BY-SA 4.0)"


class NationalProtection(BaseModel):
    """How Cape Verde's own law lists a taxon.

    Deliberately separate from `ConservationStatus`: that carries GBIF's global
    IUCN category, while this is the national list, which uses older categories
    (R, I, LR, PA) with no modern IUCN equivalent. They disagree often, and
    neither is derived from the other.
    """

    status: str | None = Field(None, description="Category code as the source prints it")
    status_criteria: str | None = None
    status_label: str | None = Field(None, description="The category as printed, in Portuguese")
    legal_protection: str | None = Field(None, description="The instrument and annex")
    endemism: str | None = None
    verbatim_name: str | None = Field(None, description="The name as the source prints it")
    dataset_id: str | None = None
    source: str = "local checklist (see /v1/sources)"


class SpeciesRanking(Linked):
    """Light ranking item: names, rank and record count only."""

    gbif_key: int | None = None
    scientific_name: str
    canonical_name: str | None = None
    authorship: str | None = None
    rank: str | None = None
    occurrence_count_cv: int | None = None


class SpeciesTop(BaseModel, Generic[T]):
    """A ranked species list plus the keys that failed to load."""

    results: list[T]
    unavailable: list[int] = Field(
        default_factory=list,
        description="GBIF species keys whose detail could not be loaded",
    )


class NameMatch(BaseModel):
    """How a written name resolved to a taxon, kept apart from the profile.

    A match is not a confirmation: a higher-rank match carries the key of a
    genus or family, not a species, and `confirmed_species` says so.
    """

    query: str
    source: Literal["gbif", "worms"]
    match_type: str | None = Field(None, description="EXACT, FUZZY, HIGHERRANK or NONE")
    confidence: int | None = Field(None, description="Match confidence 0-100, when the source states one")
    taxon_key: int | None = Field(None, description="GBIF usage key, when the source is GBIF")
    aphia_id: int | None = Field(None, description="WoRMS AphiaID, when the source is WoRMS")
    matched_name: str | None = None
    rank: str | None = None
    status: str | None = Field(None, description="Taxonomic status as the source states it")
    confirmed_species: bool = Field(
        False,
        description="True only when the match is exact or fuzzy at species level or below",
    )


class SpeciesDetail(Species):
    conservation: ConservationStatus | None = None
    national_protection: list[NationalProtection] = Field(
        default_factory=list,
        description="Every local listing of this taxon — a legal list, a national assessment, "
        "or both. Separate statements, never merged.",
    )
    summary: SpeciesSummary | None = None
    occurrence_count_cv: int | None = Field(
        None, description="GBIF occurrence records for this taxon in Cape Verde"
    )
    gbif_url: str | None = None
    name_match: NameMatch | None = Field(
        None, description="Name match details, set by /v1/species/resolve"
    )


class Coordinates(BaseModel):
    latitude: float
    longitude: float
    uncertainty_m: float | None = None


class GeoJSONFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any] | None = None
    properties: dict[str, Any] = Field(default_factory=dict)
    bbox: list[float] | None = None


class GeoJSONFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoJSONFeature]
    total: int | None = None
    limit: int | None = None
    offset: int | None = None
    retrieved_at: str | None = None
    sources: list[str] = Field(default_factory=list)


class OccurrencePhoto(BaseModel):
    """A photo with what is needed to credit it. Its licence can differ from
    the licence of the record."""

    url: str
    creator: str | None = Field(None, description="Who took the photo, or who holds the rights")
    license: str | None = Field(None, description="Licence of the photo, as the source states it")
    page: str | None = Field(None, description="Page of the photo at its publisher")


class Occurrence(Linked):
    id: str
    source: Literal["gbif", "inaturalist", "obis"]
    scientific_name: str | None = None
    aphia_id: int | None = Field(
        None, description="WoRMS AphiaID when the source states one"
    )
    vernacular_name: str | None = None
    gbif_species_key: int | None = None
    event_date: str | None = None
    year: int | None = None
    coordinates: Coordinates | None = None
    locality: str | None = None
    basis_of_record: str | None = None
    dataset: str | None = Field(None, description="Dataset title, when the source provides one")
    dataset_key: str | None = Field(None, description="Upstream dataset identifier")
    iconic_taxon: str | None = Field(None, description="Coarse group label, e.g. Aves, Insecta, Plantae")
    recorded_by: str | None = None
    license: str | None = None
    media: list[str] = Field(default_factory=list)
    photos: list[OccurrencePhoto] = Field(
        default_factory=list,
        description="Photos with their credits, at most 5. GBIF records only for now",
    )
    url: str | None = None
    taxonomy: Taxonomy = Field(default_factory=Taxonomy)


class ProtectedArea(BaseModel):
    id: str
    name: str
    designation: str | None = Field(
        None, description="Legal category, e.g. Parque Natural, Reserva Natural Integral"
    )
    island: str | None = None
    iucn_category: str | None = None
    marine: bool | None = Field(
        None, description="Always null at present: INGT does not classify areas as marine"
    )
    area_ha: float | None = None
    reported_area_km2: float | None = None
    year_established: int | None = None
    wdpa_id: int | None = None
    coordinates: Coordinates | None = Field(
        None, description="Area-weighted centroid, for a map pin"
    )
    bbox: list[float] | None = Field(
        None, description="[west, south, east, north] in EPSG:4326"
    )
    geometry: dict[str, Any] | None = Field(
        None, description="GeoJSON Polygon or MultiPolygon when the source provides it"
    )
    legal_instrument: str | None = Field(
        None, description="The decree that established or regulates the area"
    )
    legal_instrument_url: str | None = None
    url: str | None = None
    data_quality: Literal["ingt", "wdpa"] = "ingt"


class Island(BaseModel):
    id: str
    name: str
    capital: str | None = None
    group: Literal["Barlavento", "Sotavento"]
    area_km2: float
    highest_point_m: int
    inhabited: bool


class PlaceSpecies(Linked):
    """A species recorded at a place, with each source kept separate."""

    gbif_key: int | None = None
    scientific_name: str
    canonical_name: str | None = None
    occurrence_count: int | None = Field(
        None, description="GBIF occurrence records assigned to this island"
    )
    measurement_count: int = Field(
        0, description="Bundled measurements for this species at this place"
    )
    datasets: list[str] = Field(
        default_factory=list,
        description="Bundled datasets that record this species at this place",
    )


class IslandSpecies(BaseModel):
    island: Island
    total: int = Field(
        description=(
            "Items in results: bundled local species plus at most gbif_limit "
            "top GBIF species"
        )
    )
    gbif_limit: int = Field(
        description="Maximum number of top GBIF species this response can include"
    )
    gbif_capped: bool = Field(
        False,
        description=(
            "True when GBIF returned gbif_limit species, so more species may exist "
            "on the island"
        ),
    )
    results: list[PlaceSpecies]
    sources: list[str] = Field(default_factory=list)
    unavailable_sources: list[str] = Field(default_factory=list)


class ProtectedAreaSpecies(BaseModel):
    protected_area: str = Field(description="Protected area id")
    total: int
    results: list[PlaceSpecies]
    sources: list[str] = Field(default_factory=list)


class SourceInfo(BaseModel):
    key: str
    name: str
    url: str
    license: str
    publisher: str | None = None
    citation: str | None = None
    temporal_coverage: str | None = None
    notes: str | None = None
    requires_token: bool = False
    enabled: bool = True
    used_for: list[str] = Field(default_factory=list)


class SourceDetail(SourceInfo):
    """Full provenance record for one source."""

    type: str | None = None
    access: str | None = None
    retrieved_at: str | None = None
    contact: str | None = None
    version: str | None = Field(
        None, description="Bundled dataset version, e.g. 1.0.0"
    )
    changelog: str | None = Field(
        None, description="Changelog text from the dataset's CHANGELOG.md"
    )


class SourceCitation(BaseModel):
    key: str
    citation: str | None = None


class SourceCoverage(BaseModel):
    key: str
    temporal_coverage: str | None = None

class Beach(BaseModel):
    id: str
    name: str
    island: dict[str, str]
    coordinates: Coordinates | None = None
    sand: str | None = None


# --- local data (data-src/local, built into app/data/local by scripts) --------

class LocalDataset(BaseModel):
    """One local source document or dataset, with its provenance intact."""

    dataset_id: str
    title: str
    publisher: str
    url: str | None = None
    type: Literal["checklist", "occurrence", "sampling_event", "report_extract", "legal_list"]
    license: str
    access: Literal["public", "on_request", "agreement"] = "public"
    citation: str | None = None
    temporal_coverage: str | None = None
    retrieved_at: str | None = None
    contact: str | None = None
    notes: str | None = Field(
        None, description="How the figures were read, and what was deliberately left out"
    )
    version: str | None = Field(
        None, description="Bundled dataset version from datasets.csv, e.g. 1.0.0"
    )
    changelog: str | None = Field(
        None, description="Changelog text from the dataset's CHANGELOG.md"
    )


class Measurement(Linked):
    """An aggregate figure from a report, tied to a place, a period and a group.

    Reports state counts, rates and totals rather than individual records, so
    these are kept as measurements instead of being forced into occurrences.
    """

    measurement_id: str
    dataset_id: str
    event_date: str | None = Field(None, description="ISO 8601 date or interval, e.g. 2025-06/2025-10")
    island_id: str | None = None
    location_id: str | None = None
    location_label: str | None = None
    scientific_name: str | None = Field(None, description="Blank for non-taxon metrics")
    gbif_usage_key: int | None = Field(None, description="Resolved at build time")
    measurement_type: str
    measurement_value: float | None = None
    value_min: float | None = None
    value_max: float | None = None
    value_qualifier: Literal["exact", "approximate", "range", "less_than", "at_least"] = "exact"
    measurement_unit: str | None = None
    taxonomic_group: str | None = Field(None, description="As the source groups it, e.g. Líquenes")
    is_total: bool = Field(
        False, description="A total the source prints over other rows — never sum it with them"
    )
    spatial_scope: Literal[
        "national",
        "island_wide",
        "protected_area",
        "monitored_beaches",
        "site",
        "marine",
    ] | None = Field(
        None,
        description=(
            "What area the figure covers. Figures with different scopes are "
            "kept apart and never combined."
        ),
    )
    coverage: str | None = Field(
        None, description="The area or population covered, as the source describes it"
    )
    survey_method: str | None = Field(
        None, description="How the figure was collected, when the source states it"
    )
    series_id: str | None = Field(
        None,
        description=(
            "Comparable series key. Figures with different series_id are never "
            "combined, even when they share a type and place."
        ),
    )
    measurement_remarks: str | None = None
    source_section: str | None = None
    license: str | None = None


class ChecklistTaxon(Linked):
    """A taxon as a local checklist or legal list states it.

    The verbatim name is kept exactly as printed; resolved names and keys sit
    beside it, never over it.
    """

    dataset_id: str
    verbatim_name: str
    scientific_name: str
    authorship: str | None = None
    rank: str | None = None
    kingdom: str | None = None
    family: str | None = None
    vernacular_pt: str | None = None
    vernacular_kea: str | None = None
    islands: list[str] = Field(default_factory=list)
    establishment_means: str | None = None
    endemism: str | None = Field(None, description="cabo_verde, macaronesia, or blank if unstated")
    national_status: str | None = Field(
        None, description="Category code as the national list prints it (EN, VU, R, I, LR, PA, EX)"
    )
    national_status_label: str | None = Field(None, description="The category as printed")
    national_status_source: str | None = None
    status_criteria: str | None = Field(
        None, description="IUCN criteria behind the category, where the source gives them"
    )
    previous_status: str | None = Field(
        None,
        description="An earlier assessment the same source prints alongside the current one, "
        "e.g. the Leyens & Lobin (1996) category in Romeiras et al. (2015)",
    )
    legal_protection: str | None = None
    gbif_usage_key: int | None = Field(None, description="Resolved at build time")
    gbif_match_type: str | None = Field(None, description="EXACT, FUZZY, HIGHERRANK or NONE")
    gbif_confidence: int | None = Field(None, description="GBIF match confidence 0-100, when stated")
    accepted_name: str | None = None
    inat_taxon_id: int | None = None
    source_section: str | None = None
    source_page: int | None = None


# --- analytics --------------------------------------------------------------


class TimeSeriesPoint(BaseModel):
    measurement_id: str
    period: str
    value: float | None = None
    value_min: float | None = None
    value_max: float | None = None
    value_qualifier: str = "exact"
    dataset_id: str
    is_total: bool = False


class TimeSeries(BaseModel):
    series_id: str
    dataset_ids: list[str] = Field(default_factory=list)
    island_id: str | None = None
    location_id: str | None = None
    location_label: str | None = None
    species: str | None = None
    measurement_type: str
    measurement_unit: str | None = None
    taxonomic_group: str | None = None
    spatial_scope: str | None = None
    coverage: str | None = None
    survey_method: str | None = None
    points: list[TimeSeriesPoint]


class TimeSeriesResponse(BaseModel):
    series: list[TimeSeries]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class IslandRichness(BaseModel):
    island_id: str
    island: str
    period: str
    species_count: float | None = None
    endemic_species_count: float | None = None
    datasets: list[str] = Field(default_factory=list)


class SpeciesRichnessReport(BaseModel):
    results: list[IslandRichness]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class IslandEndemism(BaseModel):
    island_id: str
    island: str
    period: str
    species_count: float | None = None
    endemic_species_count: float | None = None
    endemic_percent: float | None = None
    datasets: list[str] = Field(default_factory=list)


class NationalEndemism(BaseModel):
    dataset_id: str
    period: str
    species_count: float | None = None
    endemic_species_count: float | None = None


class EndemismReport(BaseModel):
    results: list[IslandEndemism]
    national: list[NationalEndemism]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class ConservationCategory(BaseModel):
    status: str
    labels: list[str] = Field(default_factory=list)
    count: int
    endemic: int = 0


class ConservationIndicator(BaseModel):
    measurement_id: str
    dataset_id: str
    indicator: str
    value: float | None = None
    value_min: float | None = None
    value_max: float | None = None
    value_qualifier: str = "exact"
    unit: str | None = None
    period: str | None = None
    coverage: str | None = None
    spatial_scope: str | None = None
    taxonomic_group: str | None = None


class ConservationReport(BaseModel):
    by_status: list[ConservationCategory]
    indicators: list[ConservationIndicator]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class SeasonRange(BaseModel):
    island_id: str | None = None
    island: str | None = None
    period: str
    start_month: int
    end_month: int
    months: list[int]
    species: list[str] = Field(default_factory=list)
    measurement_types: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)


class SeasonalityReport(BaseModel):
    seasons: list[SeasonRange]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class MarineOccurrencePage(BaseModel):
    """One OBIS page. OBIS pages by cursor, so there is no offset."""

    total: int | None = None
    limit: int
    after: str | None = Field(None, description="Cursor used for this page")
    next_after: str | None = Field(
        None, description="Pass this occurrence id as `after` for the next page"
    )
    end_of_records: bool = False
    results: list[Occurrence]
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class MarineSpecies(BaseModel):
    """A marine name check from WoRMS plus its OBIS record count.

    The OBIS count covers OBIS area 36 (Cape Verde) and stays separate from
    GBIF totals: many OBIS records are also published to GBIF.
    """

    query: str
    name_match: NameMatch
    accepted_name: str | None = None
    accepted_aphia_id: int | None = None
    authority: str | None = None
    rank: str | None = None
    taxonomic_status: str | None = Field(None, description="Status as WoRMS states it")
    worms_url: str | None = None
    obis_occurrences_cv: int | None = Field(
        None, description="OBIS records in OBIS area 36 (Cape Verde)"
    )
    sources: list[str] = Field(default_factory=list)
    unavailable_sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None


class EndemicNameCount(BaseModel):
    name: str | None = Field(
        None,
        description="Stated value, or null when no listing of the taxon states one",
    )
    count: int


class EndemicIslandCount(BaseModel):
    island_id: str
    island: str
    count: int


class EndemicSpeciesStats(BaseModel):
    total: int = Field(description="Distinct endemic taxa")
    listings: int = Field(
        description="Checklist rows behind those taxa; one taxon can have several listings"
    )
    by_endemism: list[EndemicNameCount]
    by_kingdom: list[EndemicNameCount]
    by_establishment_means: list[EndemicNameCount]
    by_national_status: list[EndemicNameCount]
    by_island: list[EndemicIslandCount] = Field(
        default_factory=list, description="Islands named by a source"
    )
    islands_unstated: int = Field(
        description="Endemic taxa whose source does not state an island"
    )
    sources: list[str] = Field(default_factory=list)
    retrieved_at: str | None = None
