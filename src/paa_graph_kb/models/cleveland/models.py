from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Record(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Creator(_Record):
    id: int
    name: str
    description: Optional[str] = None
    qualifier: Optional[str] = None
    role: Optional[str] = None


class Provenance(_Record):
    description: Optional[str] = None
    date: Optional[str] = None


class Citation(_Record):
    page_number: Optional[str] = None


class ImageFile(_Record):
    url: Optional[str] = None


class Image(_Record):
    web: Optional[ImageFile] = None
    print: Optional[ImageFile] = None


class ClevelandArtwork(_Record):
    """The fields we use of an artwork in the Cleveland Museum of Art Open Access API, version 5."""

    id: int
    accession_number: str
    title: Optional[str] = None
    url: Optional[str] = None
    share_license_status: Optional[str] = None
    department: Optional[str] = None
    collection: Optional[str] = None
    type: Optional[str] = None
    technique: Optional[str] = None
    culture: List[str] = Field(default_factory=list)
    creation_date: Optional[str] = None
    creation_date_earliest: Optional[int] = None
    creation_date_latest: Optional[int] = None
    measurements: Optional[str] = None
    creditline: Optional[str] = None
    accession_date: Optional[str] = None
    find_spot: Optional[str] = None
    description: Optional[str] = None
    record_type: Optional[str] = None
    cover_accession_number: Optional[str] = None
    creators: List[Creator] = Field(default_factory=list)
    provenance: List[Provenance] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)
    images: Optional[Image] = None
    alternate_images: List[Image] = Field(default_factory=list)

    @field_validator("culture", "creators", "provenance", "citations", "alternate_images", mode="before")
    @classmethod
    def _null_to_empty(cls, v: Any) -> Any:
        return v or []

    @field_validator("images", mode="before")
    @classmethod
    def _empty_to_none(cls, v: Any) -> Any:
        return v or None
