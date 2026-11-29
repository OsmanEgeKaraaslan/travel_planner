"""Wikivoyage London guide listings (CC BY-SA), read automatically from its pages.

The guide's "see", "do" and "buy" listings are written by travel editors, so a place
listed there is a signal that visitors find it worth the time, which Wikidata's
sitelink count is not (live: Pimlico and Whitechapel were chosen as fillers). Listings
are stored apart from the catalogue: a listing whose Wikidata ID matches a catalogue
place marks it as guide-listed; other listed Wikidata IDs join the next catalogue
ingestion run, where they pass the usual Wikidata/Wikipedia checks. No listing becomes
a place by itself.
"""

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.contracts import LONDON_BBOX, QID
from app.ingestion.sources import WV_API, Wikimedia
from app.knowledge import GuideListing

PREFIX = "London/"
KINDS = ("see", "do", "buy")
LICENCE = "CC BY-SA 4.0"
LICENCE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
MAX_PAGES = 150
OPEN = re.compile(r"\{\{\s*(see|do|buy)\s*\|", re.IGNORECASE)

# Name words that give a listing a catalogue category when it joins ingestion.
CATEGORY_WORDS = (
    # Specific phrases first: "Abbey Road Studios" is not a church.
    ("studio", "tourist_attraction"),
    ("abbey road", "tourist_attraction"),
    ("museum", "museum"),
    ("gallery", "museum"),
    ("market", "market"),
    ("cathedral", "church"),
    ("church", "church"),
    ("abbey", "church"),
    ("chapel", "church"),
    ("palace", "palace"),
    ("castle", "castle"),
    ("bridge", "bridge"),
    ("theatre", "theatre"),
    ("opera", "theatre"),
    (" hall", "theatre"),
    ("garden", "garden"),
    ("park", "park"),
    ("square", "square"),
    ("tower", "tower"),
    ("monument", "monument"),
    ("memorial", "monument"),
    ("statue", "monument"),
    ("street", "street"),
)


def guide_category(name: str, kind: str) -> str:
    text = " " + name.casefold()
    for word, category in CATEGORY_WORDS:
        if word in text:
            return category
    return "street" if kind == "buy" else "tourist_attraction"


def _template_end(text: str, start: int) -> int:
    """Index just after the template opened at `start` (nested templates allowed)."""
    depth, i = 0, start
    while i < len(text):
        if text.startswith("{{", i):
            depth += 1
            i += 2
        elif text.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                return i
        else:
            i += 1
    return len(text)


def _split(body: str) -> list[str]:
    """Top-level `|` separated parts; pipes inside [[...]] or {{...}} stay."""
    parts, depth, current = [], 0, []
    i = 0
    while i < len(body):
        pair = body[i : i + 2]
        if pair in {"{{", "[["}:
            depth += 1
            current.append(pair)
            i += 2
            continue
        if pair in {"}}", "]]"}:
            depth = max(0, depth - 1)
            current.append(pair)
            i += 2
            continue
        if body[i] == "|" and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(body[i])
        i += 1
    parts.append("".join(current))
    return parts


def clean(value: str) -> str:
    """Wikitext to plain text: links keep their label; templates, refs and markup go."""
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", "", value, flags=re.S)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\s+([^\]]*)\]", r"\1", text)
    text = re.sub(r"'{2,}|<[^>]+>", "", text)
    return " ".join(text.split())


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def listings(wikitext: str) -> list[dict[str, Any]]:
    """The see/do/buy listings on one guide page."""
    found = []
    for match in OPEN.finditer(wikitext):
        end = _template_end(wikitext, match.start())
        body = wikitext[match.end() : end - 2]
        params: dict[str, str] = {}
        for part in _split(body):
            key, sep, value = part.partition("=")
            if sep:
                params[key.strip().casefold()] = value.strip()
        name = clean(params.get("name", ""))[:200]
        if not name:
            continue
        lat, lon = _number(params.get("lat", "")), _number(params.get("long", ""))
        west, south, east, north = LONDON_BBOX
        inside = (
            lat is not None and lon is not None and south <= lat <= north and west <= lon <= east
        )
        qid = params.get("wikidata", "").strip()
        kind = match[1].casefold()
        url = params.get("url", "").strip()
        found.append(
            {
                "kind": kind,
                "name": name,
                "qid": qid if QID.fullmatch(qid) else None,
                "latitude": lat if inside else None,
                "longitude": lon if inside else None,
                "description": clean(params.get("content", ""))[:600] or None,
                "hours": clean(params.get("hours", ""))[:200] or None,
                "price": clean(params.get("price", ""))[:200] or None,
                "url": url[:500] if url.startswith(("http://", "https://")) else None,
                "category": guide_category(name, kind),
            }
        )
    return found


def fetch(source: Wikimedia) -> list[dict[str, Any]]:
    """Every listing on the London guide pages (one listing per page and name)."""
    titles: list[str] = ["London"]
    params: dict[str, Any] = {
        "action": "query",
        "list": "allpages",
        "apprefix": PREFIX,
        "apnamespace": 0,
        "aplimit": 200,
        "format": "json",
    }
    data = source.get(WV_API, params)
    titles += [p["title"] for p in data.get("query", {}).get("allpages", [])][:MAX_PAGES]
    rows: list[dict[str, Any]] = []
    done: set[str] = set()
    for title in titles:
        page = (
            source.get(
                WV_API,
                {
                    "action": "parse",
                    "page": title,
                    "prop": "wikitext|revid",
                    "redirects": 1,
                    "format": "json",
                    "formatversion": 2,
                },
            ).get("parse")
            or {}
        )
        resolved = str(page.get("title") or "")
        if not resolved or resolved in done:
            continue  # aliases redirect to a page already read
        done.add(resolved)
        names: set[str] = set()
        for listing in listings(str(page.get("wikitext") or "")):
            if listing["name"].casefold() in names:
                continue
            names.add(listing["name"].casefold())
            rows.append(
                {
                    **listing,
                    "page": resolved[:200],
                    "revision": str(page.get("revid") or "")[:40],
                }
            )
    return rows


def store(sessions: sessionmaker[Session], rows: list[dict[str, Any]]) -> dict[str, int]:
    """Replace the stored listings with a fresh read (a removed listing disappears)."""
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.execute(delete(GuideListing))
        for row in rows:
            db.add(
                GuideListing(
                    **row,
                    licence=LICENCE,
                    retrieved_at=now,
                )
            )
    return {
        "pages": len({r["page"] for r in rows}),
        "listings": len(rows),
        "with_wikidata": sum(bool(r["qid"]) for r in rows),
    }
