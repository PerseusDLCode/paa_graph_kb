from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _blank_to_none(v: Any) -> Any:
    return None if isinstance(v, str) and not v.strip() else v


def _url_or_none(v: Any) -> Any:
    """Blank or non-URL text (the Met puts "(not assigned)" in some ULAN fields) is a missing URL."""
    return v if isinstance(v, str) and v.strip().lower().startswith(("http://", "https://")) else None


class Constituent(BaseModel):
    constituentID: Optional[int] = None
    role: Optional[str] = None
    name: Optional[str] = None
    constituentULAN_URL: Optional[str] = None
    constituentWikidata_URL: Optional[str] = None
    gender: Optional[str] = None

    model_config = ConfigDict(extra="ignore")

    _blank = field_validator("constituentULAN_URL", "constituentWikidata_URL", mode="before")(_url_or_none)


class Tag(BaseModel):
    term: Optional[str] = None
    AAT_URL: Optional[str] = None
    Wikidata_URL: Optional[str] = None

    model_config = ConfigDict(extra="ignore")

    _blank = field_validator("AAT_URL", "Wikidata_URL", mode="before")(_url_or_none)


class Measurement(BaseModel):
    elementName: Optional[str] = None
    elementDescription: Optional[str] = None
    elementMeasurements: dict[str, float] = Field(default_factory=dict)

    model_config = ConfigDict(extra="ignore")

    @field_validator("elementMeasurements", mode="before")
    @classmethod
    def _none_to_empty(cls, v: Any) -> Any:
        return {} if v is None else v


class MetObject(BaseModel):
    """One record from GET /public/collection/v1/objects/{objectID}."""

    objectID: int
    accessionNumber: Optional[str] = None
    accessionYear: Optional[int] = None
    isPublicDomain: bool = False
    isHighlight: bool = False
    isTimelineWork: bool = False

    department: Optional[str] = None
    objectName: Optional[str] = None
    title: Optional[str] = None
    culture: Optional[str] = None
    period: Optional[str] = None
    dynasty: Optional[str] = None
    reign: Optional[str] = None
    portfolio: Optional[str] = None
    classification: Optional[str] = None

    artistRole: Optional[str] = None
    artistPrefix: Optional[str] = None
    artistDisplayName: Optional[str] = None
    artistDisplayBio: Optional[str] = None
    artistSuffix: Optional[str] = None
    artistAlphaSort: Optional[str] = None
    artistNationality: Optional[str] = None
    artistBeginDate: Optional[str] = None
    artistEndDate: Optional[str] = None
    artistGender: Optional[str] = None
    artistWikidata_URL: Optional[str] = None
    artistULAN_URL: Optional[str] = None

    objectDate: Optional[str] = None
    objectBeginDate: Optional[int] = None
    objectEndDate: Optional[int] = None

    medium: Optional[str] = None
    dimensions: Optional[str] = None
    dimensionsParsed: Optional[Any] = None  # older shape of `measurements`; a list of dicts when present
    measurements: Optional[List[Measurement]] = None
    creditLine: Optional[str] = None
    rightsAndReproduction: Optional[str] = None

    geographyType: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    county: Optional[str] = None
    country: Optional[str] = None
    region: Optional[str] = None
    subregion: Optional[str] = None
    locale: Optional[str] = None
    locus: Optional[str] = None
    excavation: Optional[str] = None
    river: Optional[str] = None

    primaryImage: Optional[str] = None
    primaryImageSmall: Optional[str] = None
    additionalImages: List[str] = Field(default_factory=list)

    constituents: Optional[List[Constituent]] = None
    tags: Optional[List[Tag]] = None

    repository: Optional[str] = None
    linkResource: Optional[str] = None
    objectURL: Optional[str] = None
    objectWikidata_URL: Optional[str] = None
    GalleryNumber: Optional[str] = None
    metadataDate: Optional[str] = None

    model_config = ConfigDict(extra="ignore")

    _blank = field_validator(
        "accessionNumber", "department", "objectName", "title", "culture", "period", "dynasty", "reign",
        "classification", "objectDate", "medium", "dimensions", "creditLine", "geographyType", "city", "state",
        "county", "country", "region", "subregion", "locale", "locus", "excavation", "primaryImage",
        "primaryImageSmall", "objectURL", "objectWikidata_URL", "GalleryNumber", "accessionYear",
        "portfolio", "artistRole", "artistPrefix", "artistDisplayName", "artistDisplayBio", "artistSuffix",
        "artistAlphaSort", "artistNationality", "artistBeginDate", "artistEndDate", "artistGender",
        "artistWikidata_URL", "artistULAN_URL", "rightsAndReproduction", "river", "repository", "linkResource",
        mode="before",
    )(_blank_to_none)

    _urls = field_validator(
        "primaryImage", "primaryImageSmall", "objectURL", "objectWikidata_URL", "linkResource",
        "artistULAN_URL", "artistWikidata_URL", mode="before",
    )(_url_or_none)

    @field_validator("measurements", "constituents", "tags", mode="before")
    @classmethod
    def _drop_null_entries(cls, v: Any) -> Any:
        return [x for x in v if x is not None] if isinstance(v, list) else v

    @field_validator("additionalImages", mode="before")
    @classmethod
    def _drop_blank_urls(cls, v: Any) -> Any:
        return [u for u in (v or []) if _url_or_none(u)]
