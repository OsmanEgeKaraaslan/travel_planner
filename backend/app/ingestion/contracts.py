import hashlib
import json
import re
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

QID = re.compile(r"Q[1-9][0-9]*\Z")
LONDON_BBOX = (-0.51, 51.28, 0.34, 51.70)
MODEL_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
CATEGORIES = {
    "museum": "Q33506",
    "church": "Q16970",
    "park": "Q22698",
    "monument": "Q4989906",
    "castle": "Q23413",
    "archaeological_site": "Q839954",
    "historic_building": "Q41176",
    # Named London districts (Covent Garden, Soho, Notting Hill, South Bank) are typed
    # "area of London" (Q2755753), not neighbourhood; several roots are space-separated.
    "neighborhood": "Q123705 Q2755753",
    "bridge": "Q12280",
    "palace": "Q16560",
    "square": "Q174782 Q1788454",  # Piccadilly Circus is typed road junction
    "market": "Q132510",
    "tower": "Q12518",
    "garden": "Q1107656",
    "tourist_attraction": "Q570116",
    "street": "Q21000333",  # shopping street: Oxford Street, Regent Street, Carnaby Street
    # Theatre buildings, concert halls and opera houses (Shakespeare's Globe, Royal
    # Albert Hall, Royal Opera House); live, literature and music fans got none.
    "theatre": "Q24354 Q1060829 Q153562",
}
# Broad classes use one subclass step so public WDQS stays bounded.
SHALLOW_CATEGORIES = frozenset(
    {
        "historic_building",
        "neighborhood",
        "square",
        "market",
        "garden",
        "tourist_attraction",
        "street",
        "theatre",
    }
)


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class SourceData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["wikidata", "wikipedia"]
    external_id: str
    revision: str
    url: str
    modified_at: datetime
    licence: str
    licence_url: str
    attribution: dict[str, Any]
    permissions: dict[str, bool]
    claims: dict[str, Any]
    pointers: dict[str, str]

    @field_validator("modified_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Source timestamp requires timezone")
        return value


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qid: str
    kind: Literal["place", "destination"]
    category: str
    name: str = Field(min_length=1, max_length=200)
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    country_code: str = "ZZ"
    timezone: str = "Etc/UTC"
    sources: list[SourceData]
    tags: list[dict[str, str]] = Field(default_factory=list)
    # Wikidata sitelink count: how many Wikimedia projects describe the entity.
    popularity: int = Field(default=0, ge=0, le=10000)
    image_file: str | None = Field(default=None, max_length=255)
    image: dict[str, str] | None = None

    @field_validator("qid")
    @classmethod
    def qid_valid(cls, value: str) -> str:
        if not QID.fullmatch(value):
            raise ValueError("Invalid Wikidata identity")
        return value


class IngestionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_agent: str = Field(min_length=20, max_length=300)
    wikipedia: bool = True
    destinations: int = Field(default=20, ge=15, le=50)
    per_category: int = Field(default=60, ge=1, le=250)
    max_places: int = Field(default=2000, ge=1, le=2000)
    max_seconds: int = Field(default=1800, ge=1, le=1800)
    max_bytes: int = Field(default=500_000_000, ge=1000, le=500_000_000)
    refresh_days: int = Field(default=30, ge=1, le=365)
    maxlag: int = Field(default=5, ge=1, le=10)
    template_version: str = "evidence-v3"
    embedding_profile: str = "bge-small-en-v1.5-cls-v1"
    model_revision: str = MODEL_REVISION
    categories: dict[str, str] = Field(default_factory=lambda: dict(CATEGORIES))
    bbox: tuple[float, float, float, float] = LONDON_BBOX
    scope_qid: str = "Q84"

    @model_validator(mode="after")
    def scope_valid(self) -> "IngestionConfig":
        if self.categories != CATEGORIES or self.bbox != LONDON_BBOX or self.scope_qid != "Q84":
            raise ValueError("Only the reviewed London scope/taxonomy is supported in Phase 2")
        if self.model_revision != MODEL_REVISION:
            raise ValueError("Unreviewed embedding model revision")
        return self


class Embeddings(Protocol):
    name: str
    revision: str

    def encode(self, texts: list[str]) -> list[list[float]]: ...


class SourceFailure(Exception):
    """A bounded external failure; checkpoint and defer rather than invent data."""


class Deferred(SourceFailure):
    pass
