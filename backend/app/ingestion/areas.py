"""London districts and boroughs from Wikidata (CC0), read automatically.

Travellers describe where they stay and which parts of London they want in their own
words ("my friend's flat in Walthamstow", "nothing in the City", "Camden"). The catalogue
holds places to visit, not districts (live: Croydon, Clapham and Camden were missing), so
this table gives each Wikidata "area of London" (Q2755753) and London borough (Q211690),
plus the City of London, a centre and a radius. Nothing here becomes a place to visit.
"""

import math
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.contracts import LONDON_BBOX, QID
from app.ingestion.sources import QUERY_API, WD_API, Wikimedia, statement_values
from app.knowledge import Area

LICENCE = "CC0-1.0"
# The City of London is its own type of entity (a city and ceremonial county); it is a
# scope identity like London itself (Q84), not a selected place.
CITY_OF_LONDON = "Q23311"
BATCH = 25
MAX_AREAS = 1500
# Radius when Wikidata gives no area: districts are a walk across, boroughs a few km.
DEFAULT_RADIUS_M = {"area": 1200, "borough": 3500, "city": 1100}
MIN_RADIUS_M, MAX_RADIUS_M = 500, 6000
# Square metres per unit Wikidata uses for area (P2046).
UNITS = {
    "Q712226": 1_000_000.0,  # square kilometre
    "Q25343": 1.0,  # square metre
    "Q35852": 10_000.0,  # hectare
    "Q81292": 4046.8564224,  # acre
    "Q232291": 2_589_988.110336,  # square mile
}


def area_query() -> str:
    return """SELECT ?item ?kind WHERE {
 { ?item wdt:P31 wd:Q2755753 . BIND("area" AS ?kind) }
 UNION { ?item wdt:P31 wd:Q211690 . BIND("borough" AS ?kind) }
}"""


def radius(entity: dict[str, Any], kind: str) -> int:
    """Radius of a circle with the entity's area, or the default for its kind."""
    for value in statement_values(entity, "P2046"):
        if not isinstance(value, dict):
            continue
        unit = str(value.get("unit", "")).rsplit("/", 1)[-1]
        try:
            amount = float(value.get("amount", "nan")) * UNITS[unit]
        except (KeyError, TypeError, ValueError):
            continue
        if amount > 0 and math.isfinite(amount):
            metres = math.sqrt(amount / math.pi)
            return round(min(MAX_RADIUS_M, max(MIN_RADIUS_M, metres)))
    return DEFAULT_RADIUS_M[kind]


def record(qid: str, kind: str, entity: dict[str, Any]) -> dict[str, Any] | None:
    """A stored row, or None for an entity without an English label or a London point."""
    label = (entity.get("labels") or {}).get("en", {}).get("value")
    if not isinstance(label, str) or not label.strip():
        return None
    point = next(
        (
            v
            for v in statement_values(entity, "P625")
            if isinstance(v, dict) and "latitude" in v and "longitude" in v
        ),
        None,
    )
    if point is None:
        return None
    latitude, longitude = float(point["latitude"]), float(point["longitude"])
    west, south, east, north = LONDON_BBOX
    if not (south <= latitude <= north and west <= longitude <= east):
        return None
    aliases = [
        str(a.get("value"))[:200]
        for a in (entity.get("aliases") or {}).get("en", [])
        if isinstance(a, dict) and a.get("value")
    ][:20]
    return {
        "qid": qid,
        "name": " ".join(label.split())[:200],
        "aliases": aliases,
        "kind": kind,
        "latitude": latitude,
        "longitude": longitude,
        "radius_m": radius(entity, kind),
    }


def fetch(source: Wikimedia) -> list[dict[str, Any]]:
    """Every London area with an English name and a point inside the London scope."""
    rows = source.get(QUERY_API, {"query": area_query(), "format": "json"})["results"]["bindings"]
    kinds: dict[str, str] = {CITY_OF_LONDON: "city"}
    for row in rows:
        qid = str(row.get("item", {}).get("value", "")).rsplit("/", 1)[-1]
        kind = str(row.get("kind", {}).get("value", ""))
        if QID.fullmatch(qid) and kind in DEFAULT_RADIUS_M:
            # A borough that is also typed as an area stays a borough (it is larger).
            if kinds.get(qid) not in {"borough", "city"}:
                kinds[qid] = kind
    ids = list(kinds)[:MAX_AREAS]
    found: list[dict[str, Any]] = []
    for start in range(0, len(ids), BATCH):
        batch = ids[start : start + BATCH]
        entities = source.get(
            WD_API,
            {
                "action": "wbgetentities",
                "ids": "|".join(batch),
                "props": "labels|aliases|claims",
                "languages": "en",
                "format": "json",
                "maxlag": source.config.maxlag,
            },
        ).get("entities", {})
        for qid in batch:
            row = record(qid, kinds[qid], entities.get(qid) or {})
            if row:
                found.append(row)
    return found


def store(sessions: sessionmaker[Session], rows: list[dict[str, Any]]) -> dict[str, int]:
    """Replace the stored areas with a fresh read."""
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.execute(delete(Area))
        for row in rows:
            db.add(Area(**row, licence=LICENCE, retrieved_at=now))
    return {
        "areas": len(rows),
        "boroughs": sum(r["kind"] == "borough" for r in rows),
        "with_aliases": sum(bool(r["aliases"]) for r in rows),
    }
