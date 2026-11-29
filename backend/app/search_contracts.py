"""Public search contracts. Constraints are enforced before either retrieval branch."""

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, Strict, field_validator, model_validator

# JSON integers remain valid coordinates, but booleans and numeric strings do not.
FiniteNumber = Annotated[float, Strict(), Field(allow_inf_nan=False)]

Category = Literal[
    "museum",
    "church",
    "park",
    "monument",
    "castle",
    "archaeological_site",
    "historic_building",
    "neighborhood",
    "bridge",
    "palace",
    "square",
    "market",
    "tower",
    "garden",
    "tourist_attraction",
    "street",
    "theatre",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Radius(Contract):
    latitude: FiniteNumber = Field(ge=-90, le=90)
    longitude: FiniteNumber = Field(ge=-180, le=180)
    km: FiniteNumber = Field(gt=0, le=500)


class Bounds(Contract):
    west: FiniteNumber = Field(ge=-180, le=180)
    south: FiniteNumber = Field(ge=-90, le=90)
    east: FiniteNumber = Field(ge=-180, le=180)
    north: FiniteNumber = Field(ge=-90, le=90)

    @model_validator(mode="after")
    def latitude_order(self) -> "Bounds":
        if self.south > self.north:
            raise ValueError("south must not exceed north")
        return self


class SearchRequest(Contract):
    query: str = Field(min_length=1, max_length=240)
    language: Literal["en"] = "en"
    limit: int = Field(default=10, ge=1, le=20, strict=True)
    country_codes: list[str] = Field(default_factory=list, max_length=20)
    exclude_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    tag_ids: list[str] = Field(default_factory=list, max_length=20)
    radius: Radius | None = None
    bounds: Bounds | None = None

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if any(ord(char) < 32 or ord(char) == 127 for char in normalized):
            raise ValueError("Control characters are not searchable text")
        return normalized

    @field_validator("country_codes")
    @classmethod
    def countries(cls, values: list[str]) -> list[str]:
        if any(len(v) != 2 or not v.isascii() or not v.isalpha() for v in values):
            raise ValueError("ISO alpha-2 country codes required")
        return sorted(set(v.upper() for v in values))

    @field_validator("tag_ids")
    @classmethod
    def tags(cls, values: list[str]) -> list[str]:
        from app.ingestion.contracts import QID

        if any(not QID.fullmatch(v) for v in values):
            raise ValueError("Wikidata tag identifiers required")
        return sorted(set(values))


class PlaceSearch(SearchRequest):
    destination_id: uuid.UUID | None = None
    categories: list[Category] = Field(default_factory=list, max_length=15)
    exclude_categories: list[Category] = Field(default_factory=list, max_length=15)


class DestinationSearch(SearchRequest):
    coverage: Literal["discovery_only", "planning_supported"] | None = None


class Citation(Contract):
    source_id: uuid.UUID
    provider: Literal["wikidata", "wikipedia"]
    revision: str
    url: str
    licence: str
    licence_url: str
    attribution: dict[str, Any]


class Evidence(Contract):
    document_id: uuid.UUID
    text: str
    citations: list[Citation]


class SearchHit(Contract):
    id: uuid.UUID
    wikidata_id: str
    name: str
    category: str | None
    latitude: float | None
    longitude: float | None
    country_code: str | None
    coverage: Literal["discovery_only", "planning_supported", "cultural_knowledge_only"]
    score: float
    distance_km: float | None = None
    evidence: list[Evidence]


class SearchResponse(Contract):
    kind: Literal["place", "destination"]
    mode: Literal["hybrid", "lexical_only", "vector_only"]
    profile: str | None
    results: list[SearchHit]
    warnings: list[str]
    evidence_tokens: int
