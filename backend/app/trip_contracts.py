"""Contracts for the understand / select / narrate model steps.

The model only fills these shapes; the server validates every answer again and
decides what can actually be applied, verified or must be reported as unknown.
"""

from datetime import date, time
from typing import Any, Literal

from pydantic import Field, field_validator

from app.search_contracts import Category, Contract

Diet = Literal["vegetarian", "vegan", "halal", "kosher", "gluten_free"]
# OpenStreetMap `cuisine` values (lower case, as Geoapify reports them).
CUISINES: tuple[str, ...] = (
    "british",
    "chinese",
    "indian",
    "italian",
    "japanese",
    "thai",
    "french",
    "turkish",
    "lebanese",
    "mexican",
    "korean",
    "vietnamese",
    "greek",
    "spanish",
    "middle_eastern",
    "american",
    "caribbean",
    "african",
    "persian",
    "pizza",
    "burger",
    "seafood",
    "fish_and_chips",
    "sushi",
    "steak_house",
    "vegan_food",
)
Cuisine = Literal[CUISINES]  # type: ignore[valid-type]
CATALOGUE: tuple[str, ...] = Category.__args__  # type: ignore[attr-defined]
NeedStatus = Literal["applied", "partly", "not_applied", "not_verifiable"]


def _short(values: list[str], limit: int) -> list[str]:
    seen: list[str] = []
    for value in values:
        text = " ".join(str(value).split())[:limit]
        if text and text.casefold() not in {v.casefold() for v in seen}:
            seen.append(text)
    return seen


class TripRequest(Contract):
    intent: Literal["plan", "question", "out_of_scope"]
    unsupported_places: list[str] = Field(default_factory=list, max_length=5)
    date_from: date | None = None
    days: int | None = Field(default=None, ge=1, le=5)
    first_day_start: time | None = None
    last_day_end: time | None = None
    airport_arrival_at: time | None = None
    airport_return_by: time | None = None
    arrival_heathrow_terminal: Literal[2, 3, 4, 5] | None = None
    return_heathrow_terminal: Literal[2, 3, 4, 5] | None = None
    # Daily sightseeing hours the user states or implies ("we sleep in", "out till late").
    day_start: time | None = None
    day_end: time | None = None
    interests: list[str] = Field(default_factory=list, max_length=6)
    must_see: list[str] = Field(default_factory=list, max_length=6)
    # Places the user says they have already seen: never planned again.
    visited: list[str] = Field(default_factory=list, max_length=10)
    avoid_categories: list[str] = Field(default_factory=list, max_length=15)
    # Places and kinds of places the user does not want ("Madame Tussauds", "modern art").
    avoid_places: list[str] = Field(default_factory=list, max_length=10)
    avoid_themes: list[str] = Field(default_factory=list, max_length=6)
    # Where the user stays and the longest journey from there they accept.
    base: str | None = Field(default=None, max_length=80)
    max_travel_minutes: int | None = Field(default=None, ge=10, le=180)
    # Parts of London to keep the trip within, and parts not to visit.
    areas: list[str] = Field(default_factory=list, max_length=4)
    avoid_areas: list[str] = Field(default_factory=list, max_length=4)
    accessibility: Literal["none", "wheelchair", "limited_mobility"] = "none"
    walking: Literal["keen", "normal", "low", "very_low"] = "normal"
    max_walk_m_day: int | None = Field(default=None, strict=True, ge=0, le=40000)
    max_walk_m_leg: int | None = Field(default=None, strict=True, ge=0, le=10000)
    travel_mode: Literal["walk", "transit", "unsupported"] | None = None
    reject_travel_estimates: bool = False
    pace: Literal["slow", "normal", "fast"] = "normal"
    diet: list[Diet] = Field(default_factory=list, max_length=5)
    # Cuisines the user wants to try; each refined day's food search uses one in turn.
    cuisines: list[Cuisine] = Field(default_factory=list, max_length=3)
    budget: Literal["low", "normal", "high"] | None = None
    budget_pence: int | None = Field(default=None, strict=True, ge=0, le=10000000)
    with_children: bool = False
    other_needs: list[str] = Field(default_factory=list, max_length=6)
    # ISO 639-1 code of the user's messages; explanations are written in it.
    language: str = Field(default="en", pattern=r"^[a-z]{2}$")

    @field_validator("unsupported_places", "interests", "must_see", mode="before")
    @classmethod
    def short_names(cls, value: Any) -> list[str]:
        return _short(value or [], 80)[:6]

    @field_validator("visited", mode="before")
    @classmethod
    def visited_names(cls, value: Any) -> list[str]:
        return _short(value or [], 80)[:10]

    @field_validator("avoid_places", mode="before")
    @classmethod
    def avoided_names(cls, value: Any) -> list[str]:
        return _short(value or [], 80)[:10]

    @field_validator("avoid_themes", mode="before")
    @classmethod
    def avoided_themes(cls, value: Any) -> list[str]:
        return _short(value or [], 60)[:6]

    @field_validator("areas", "avoid_areas", mode="before")
    @classmethod
    def area_names(cls, value: Any) -> list[str]:
        return _short(value or [], 80)[:4]

    @field_validator("base", mode="before")
    @classmethod
    def base_name(cls, value: Any) -> str | None:
        text = " ".join(str(value or "").split())[:80]
        return text or None

    @field_validator("max_travel_minutes", mode="before")
    @classmethod
    def travel_minutes(cls, value: Any) -> int | None:
        # An impossible limit is dropped rather than trusted.
        return value if type(value) is int and 10 <= value <= 180 else None

    @field_validator("other_needs", mode="before")
    @classmethod
    def short_needs(cls, value: Any) -> list[str]:
        return _short(value or [], 120)[:6]

    @field_validator("language", mode="before")
    @classmethod
    def language_code(cls, value: Any) -> str:
        text = str(value or "en").strip().casefold()[:2]
        return text if len(text) == 2 and text.isalpha() and text.isascii() else "en"

    @field_validator("cuisines", mode="before")
    @classmethod
    def known_cuisines(cls, value: Any) -> list[str]:
        # Unknown cuisine words are dropped rather than trusted; vegan food is a diet.
        return [v for v in dict.fromkeys(value or []) if v in CUISINES and v != "vegan_food"][:3]

    @field_validator("avoid_categories", mode="before")
    @classmethod
    def catalogue_only(cls, value: Any) -> list[str]:
        # Unknown category words are dropped rather than trusted.
        return [v for v in dict.fromkeys(value or []) if v in CATALOGUE]


class Need(Contract):
    need: str = Field(max_length=160)
    status: NeedStatus
    detail: str = Field(max_length=300)
    note: str | None = Field(default=None, max_length=300)


def nullable(kind: str, **extra: Any) -> dict[str, Any]:
    return {"type": [kind, "null"], **extra}


UNDERSTAND_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["intent", "interests", "must_see", "diet", "other_needs"],
    "properties": {
        "intent": {"type": "string", "enum": ["plan", "question", "out_of_scope"]},
        "unsupported_places": {"type": "array", "items": {"type": "string"}},
        "date_from": nullable("string", description="YYYY-MM-DD"),
        "days": nullable("integer", minimum=1, maximum=5),
        "first_day_start": nullable("string", description="HH:MM local, or null"),
        "last_day_end": nullable("string", description="HH:MM local, or null"),
        "airport_arrival_at": nullable("string", description="Stated airport arrival HH:MM"),
        "airport_return_by": nullable("string", description="Stated deadline at airport HH:MM"),
        "arrival_heathrow_terminal": nullable("integer", enum=[2, 3, 4, 5, None]),
        "return_heathrow_terminal": nullable("integer", enum=[2, 3, 4, 5, None]),
        "language": {"type": "string", "description": "ISO 639-1 code, e.g. en, tr"},
        "day_start": nullable("string", description="HH:MM local, or null"),
        "day_end": nullable("string", description="HH:MM local, or null"),
        "interests": {"type": "array", "items": {"type": "string"}},
        "must_see": {"type": "array", "items": {"type": "string"}},
        "visited": {"type": "array", "items": {"type": "string"}},
        "avoid_places": {"type": "array", "items": {"type": "string"}},
        "avoid_themes": {"type": "array", "items": {"type": "string"}},
        "base": nullable("string"),
        "max_travel_minutes": nullable("integer", minimum=10, maximum=180),
        "areas": {"type": "array", "items": {"type": "string"}},
        "avoid_areas": {"type": "array", "items": {"type": "string"}},
        "avoid_categories": {
            "type": "array",
            "items": {"type": "string", "enum": list(CATALOGUE)},
        },
        "accessibility": {"type": "string", "enum": ["none", "wheelchair", "limited_mobility"]},
        "walking": {"type": "string", "enum": ["keen", "normal", "low", "very_low"]},
        "max_walk_m_day": nullable("integer", minimum=0, maximum=40000),
        "max_walk_m_leg": nullable("integer", minimum=0, maximum=10000),
        "travel_mode": nullable("string", enum=["walk", "transit", "unsupported", None]),
        "reject_travel_estimates": {"type": "boolean"},
        "pace": {"type": "string", "enum": ["slow", "normal", "fast"]},
        "diet": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": ["vegetarian", "vegan", "halal", "kosher", "gluten_free"],
            },
        },
        "cuisines": {"type": "array", "items": {"type": "string", "enum": list(CUISINES)}},
        "budget": nullable("string", enum=["low", "normal", "high", None]),
        "budget_pence": nullable("integer", minimum=0, maximum=10000000),
        "with_children": {"type": "boolean"},
        "other_needs": {"type": "array", "items": {"type": "string"}},
    },
}

SELECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["stops"],
    "properties": {
        "stops": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["n", "reason"],
                "properties": {
                    "n": {"type": "integer"},
                    "reason": {"type": "string"},
                    "minutes": {"type": "integer"},
                },
            },
        }
    },
}

PROPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["stops"],
    "properties": {
        "stops": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "reason"],
                "properties": {
                    "name": {"type": "string"},
                    "reason": {"type": "string"},
                    "minutes": {"type": "integer"},
                },
            },
        }
    },
}

NARRATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["overview", "stops", "needs"],
    "properties": {
        "overview": {"type": "string"},
        "stops": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["n", "why"],
                "properties": {
                    "n": {"type": "integer"},
                    "why": {"type": "string"},
                    "photo_tip": {"type": "string"},
                    "sources": {"type": "array", "items": {"type": "integer"}},
                },
            },
        },
        "needs": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["i", "note"],
                "properties": {"i": {"type": "integer"}, "note": {"type": "string"}},
            },
        },
    },
}
