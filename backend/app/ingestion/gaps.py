"""Catalogue gaps: places plans asked for that the catalogue does not hold.

Two sources of names, both found automatically:

- names the model proposed that could not be grounded (the `unverified` list of each
  `select_trip` receipt; live: Camden Market, Sky Garden, Brick Lane, Chinatown);
- Wikivoyage guide listings without a Wikidata ID (sights, activities and markets).

Each name is looked up in Wikidata (`wbsearchentities`). A result is kept only when its
label or alias is the name, it has coordinates inside the London boundary and, for a
guide listing, lies within 500 m of the listing. The output is a list of
`{"qid", "category", "name", "source"}` for `ingest run --extra`, where every place
passes the same licence, boundary, still-standing and type checks as discovered places.
Nothing is published by this step.
"""

import math
import re
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent_models import ToolExecution
from app.ingestion.contracts import CATEGORIES, LONDON_BBOX
from app.ingestion.sources import WD_API, Wikimedia, statement_values
from app.knowledge import GuideListing, SourceRecord

QID = re.compile(r"Q[1-9][0-9]{0,11}")
NEAR_M = 500
# Guide "do" listings include cinemas, arcades and pubs: things to do, not places to visit
# (first live run: Vue Piccadilly, Curzon Bloomsbury, Namco Funscape). Checked against
# the name and the Wikidata description.
NOT_A_SIGHT = re.compile(
    r"\b(cinemas?|cineworld|odeon|vue|picturehouse|curzon|everyman|imax|multiplex|arcade|"
    r"funscape|bowling|casino|gym|leisure cent\w*|sports? cent\w*|football club|pub|bar|"
    r"nightclub|comedy club|restaurant|shop|supermarket)\b",
    re.IGNORECASE,
)
MAX_NAMES = 200
# Direct Wikidata types not among the discovery roots, by catalogue category.
TYPES = {
    "Q37654": "market",
    "Q330284": "market",
    "Q1251403": "market",  # covered market
    "Q79007": "street",
    "Q34442": "street",
    "Q2755753": "neighborhood",
    "Q123705": "neighborhood",
    "Q22698": "park",
    "Q1107656": "garden",
    "Q30326995": "garden",  # elevated park (Sky Garden)
}
ROOTS = {qid: category for category, roots in CATEGORIES.items() for qid in roots.split()}
# Words in a Wikidata description, in order of preference, when no type matches.
DESCRIBED = (
    ("market", "market"),
    ("street", "street"),
    ("district", "neighborhood"),
    ("area of london", "neighborhood"),
    ("neighbourhood", "neighborhood"),
    ("museum", "museum"),
    ("gallery", "museum"),
    ("cathedral", "church"),
    ("church", "church"),
    ("theatre", "theatre"),
    ("bridge", "bridge"),
    ("square", "square"),
    ("garden", "garden"),
    ("park", "park"),
    ("palace", "palace"),
)


def key(name: str) -> str:
    text = name.casefold().replace("&", " and ").replace("saint ", "st ")
    words = [w for w in re.sub(r"[^\w\s]", " ", text).split() if w != "the"]
    return " ".join(words)


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    dx = math.radians(b[1] - a[1]) * math.cos(lat)
    dy = math.radians(b[0] - a[0])
    return 6_371_000 * math.hypot(dx, dy)


def category_of(entity: dict[str, Any], description: str) -> str:
    for value in statement_values(entity, "P31"):
        qid = value.get("id") if isinstance(value, dict) else value
        if isinstance(qid, str) and (qid in TYPES or qid in ROOTS):
            return TYPES.get(qid) or ROOTS[qid]
    text = description.casefold()
    return next((c for word, c in DESCRIBED if word in text), "tourist_attraction")


def coordinates(entity: dict[str, Any]) -> tuple[float, float] | None:
    for value in statement_values(entity, "P625"):
        if isinstance(value, dict) and "latitude" in value and "longitude" in value:
            return float(value["latitude"]), float(value["longitude"])
    return None


def requested_names(sessions: sessionmaker[Session]) -> list[dict[str, Any]]:
    """Names to look up: unverified model proposals first, then QID-less guide listings."""
    names: dict[str, dict[str, Any]] = {}
    with sessions() as db:
        for (result,) in db.execute(
            select(ToolExecution.result).where(ToolExecution.tool == "select_trip")
        ):
            data = (result or {}).get("data") or {}
            for name in data.get("unverified") or []:
                if isinstance(name, str) and key(name):
                    names.setdefault(key(name), {"name": name[:80], "source": "plan"})
        for name, category, lat, lon in db.execute(
            select(
                GuideListing.name,
                GuideListing.category,
                GuideListing.latitude,
                GuideListing.longitude,
            ).where(
                GuideListing.qid.is_(None),
                GuideListing.latitude.is_not(None),
                or_(
                    GuideListing.kind.in_(("see", "do")),
                    and_(GuideListing.kind == "buy", GuideListing.category == "market"),
                ),
            )
        ):
            names.setdefault(
                key(name),
                {
                    "name": name[:80],
                    "source": "guide",
                    "category": category,
                    "near": (float(lat), float(lon)),
                },
            )
    return list(names.values())[:MAX_NAMES]


def resolve(source: Wikimedia, wanted: dict[str, Any]) -> dict[str, str] | None:
    """The Wikidata place a name stands for, with a catalogue category, or None."""
    if NOT_A_SIGHT.search(wanted["name"]):
        return None
    found = source.get(
        WD_API,
        {
            "action": "wbsearchentities",
            "search": wanted["name"],
            "language": "en",
            "type": "item",
            "limit": 5,
            "format": "json",
        },
    ).get("search", [])
    target = key(wanted["name"])
    hits = [
        h
        for h in found
        if isinstance(h, dict)
        and QID.fullmatch(str(h.get("id", "")))
        and not NOT_A_SIGHT.search(str(h.get("description", "")))
        and target
        in {key(str(h.get("label", ""))), key(str((h.get("match") or {}).get("text", "")))}
    ]
    if not hits:
        return None
    entities = source.entities([h["id"] for h in hits])
    west, south, east, north = LONDON_BBOX
    for hit in hits:
        entity = entities.get(hit["id"]) or {}
        point = coordinates(entity)
        if point is None or not (south <= point[0] <= north and west <= point[1] <= east):
            continue
        if wanted.get("near") and metres(point, wanted["near"]) > NEAR_M:
            continue
        category = wanted.get("category") or category_of(entity, str(hit.get("description", "")))
        if category not in CATEGORIES:
            category = "tourist_attraction"
        return {
            "qid": hit["id"],
            "category": category,
            "name": wanted["name"],
            "source": wanted["source"],
        }
    return None


def find(sessions: sessionmaker[Session], source: Wikimedia) -> dict[str, Any]:
    """Resolve requested names; places already catalogued are reported, not repeated."""
    with sessions() as db:
        known = set(
            db.scalars(
                select(SourceRecord.external_id).where(
                    SourceRecord.provider == "wikidata", SourceRecord.place_id.is_not(None)
                )
            ).all()
        )
    extra: list[dict[str, str]] = []
    catalogued: list[str] = []
    unresolved: list[str] = []
    for wanted in requested_names(sessions):
        place = resolve(source, wanted)
        if place is None:
            unresolved.append(wanted["name"])
        elif place["qid"] in known:
            catalogued.append(wanted["name"])
        elif all(e["qid"] != place["qid"] for e in extra):
            extra.append(place)
    return {"extra": extra, "already_catalogued": catalogued, "unresolved": unresolved}
