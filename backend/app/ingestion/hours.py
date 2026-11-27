"""OpenStreetMap opening hours for catalogue places (ODbL, attributed).

Hours are volatile, so they are kept apart from the catalogue's embedded text: one
`opening_hours` value per place with its OpenStreetMap elements and retrieval time,
refreshed by `ingest hours`. Places are matched by their Wikidata ID (the OSM
`wikidata` tag), never by name. The planner treats these hours as provider-reported
(not official) and ignores them after HOURS_MAX_AGE.
"""

import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.contracts import LONDON_BBOX, SourceFailure
from app.knowledge import SourceRecord
from app.models import Place

OVERPASS = "https://overpass-api.de/api/interpreter"
LICENCE = "ODbL-1.0"
ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"
HOURS_MAX_AGE = timedelta(days=120)
MAX_RESPONSE_BYTES = 20_000_000
QID = re.compile(r"Q[1-9]\d{0,9}")
OSM_TYPES = frozenset({"node", "way", "relation"})


def query(bbox: tuple[float, float, float, float] = LONDON_BBOX) -> str:
    west, south, east, north = bbox
    return (
        f"[out:json][timeout:180][bbox:{south},{west},{north},{east}];"
        'nwr["wikidata"]["opening_hours"];out tags;'
    )


RETRY_STATUS = frozenset({429, 502, 503, 504})


def fetch(
    client: httpx.Client, sleep: Callable[[float], None] = time.sleep, attempts: int = 3
) -> list[dict[str, str]]:
    """One bounded Overpass request for every tagged element in the London scope.

    Busy public endpoints answer 429/502/503/504 (live: 502 once); those and network
    errors are retried twice with a pause, then the refresh fails without changes.
    """
    for attempt in range(attempts):
        try:
            response = client.post(OVERPASS, data={"data": query()})
        except httpx.HTTPError as exc:
            if attempt + 1 == attempts:
                raise SourceFailure(f"Overpass request failed: {type(exc).__name__}") from exc
            sleep(30 * (attempt + 1))
            continue
        if response.status_code in RETRY_STATUS and attempt + 1 < attempts:
            sleep(30 * (attempt + 1))
            continue
        break
    if response.status_code != 200:
        raise SourceFailure(f"Overpass returned HTTP {response.status_code}")
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise SourceFailure("Overpass response too large")
    rows = []
    for element in response.json().get("elements", []):
        tags = element.get("tags") or {}
        qid, hours = tags.get("wikidata"), tags.get("opening_hours")
        kind, number = element.get("type"), element.get("id")
        if (
            not isinstance(qid, str)
            or not QID.fullmatch(qid)
            or not isinstance(hours, str)
            or not 0 < len(hours) <= 500
            or kind not in OSM_TYPES
            or not isinstance(number, int)
        ):
            continue
        rows.append(
            {"qid": qid, "hours": hours, "url": f"https://www.openstreetmap.org/{kind}/{number}"}
        )
    return rows


def apply(
    sessions: sessionmaker[Session], rows: list[dict[str, str]], now: datetime | None = None
) -> dict[str, int]:
    """Store hours on matched places; places no longer tagged lose stale hours."""
    now = now or datetime.now(UTC)
    found: dict[str, dict[str, set[str]]] = {}
    for row in rows:
        entry = found.setdefault(row["qid"], {"hours": set(), "urls": set()})
        entry["hours"].add(row["hours"])
        entry["urls"].add(row["url"])
    with sessions.begin() as db:
        places: dict[str, Any] = {
            qid: place_id
            for qid, place_id in db.execute(
                select(SourceRecord.external_id, SourceRecord.place_id).where(
                    SourceRecord.provider == "wikidata", SourceRecord.place_id.is_not(None)
                )
            ).all()
        }
        db.execute(update(Place).values(opening_hours=None))
        stored = conflicting = 0
        for qid, entry in found.items():
            place_id = places.get(qid)
            if place_id is None:
                continue
            values = sorted(entry["hours"])
            conflicting += len(values) > 1
            db.execute(
                update(Place)
                .where(Place.id == place_id)
                .values(
                    opening_hours={
                        # Several different values stay as a list; the planner then
                        # treats the hours as unknown rather than choosing one.
                        "value": values[:3],
                        "sources": sorted(entry["urls"])[:5],
                        "licence": LICENCE,
                        "attribution": ATTRIBUTION,
                        "retrieved_at": now.isoformat(),
                    }
                )
            )
            stored += 1
    return {"elements": len(rows), "places_with_hours": stored, "conflicting": conflicting}


def stored_fact(value: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """A stored value as a provider-reported fact, or None when missing or stale."""
    if not isinstance(value, dict):
        return None
    try:
        retrieved = datetime.fromisoformat(str(value["retrieved_at"]))
    except (KeyError, ValueError):
        return None
    if (now or datetime.now(UTC)) - retrieved > HOURS_MAX_AGE:
        return None
    return {
        "value": value.get("value"),
        "evidence": "provider_reported",
        "citations": [
            {"url": url, "attribution": ATTRIBUTION}
            for url in value.get("sources", [])
            if isinstance(url, str) and url.startswith("https://www.openstreetmap.org/")
        ],
    }
