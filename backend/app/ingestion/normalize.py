import re
from datetime import datetime
from typing import Any

from app.ingestion.contracts import Candidate, SourceData
from app.ingestion.sources import (
    CC0,
    CCBYSA,
    entity_ids,
    page_revision_url,
    safe_official_url,
    statement_values,
)
from app.visit_evidence import exact_wikidata_date

PROPERTIES = {"P149": "style", "P135": "style", "P2348": "period", "P101": "theme", "P921": "theme"}


def format_source_date(value: Any) -> str:
    if not isinstance(value, dict) or not isinstance(value.get("time"), str):
        return ""
    match = re.match(r"([+-])(\d+)-(\d{2})-(\d{2})", value["time"])
    if not match:
        return ""
    sign, raw_year, month, day = match.groups()
    year = int(raw_year)
    era = " BCE" if sign == "-" else ""
    precision = value.get("precision", 9)
    if precision < 7:
        return "broad historical period; see source precision"
    if precision == 7:
        century = (year - 1) // 100 + 1
        suffix = (
            "th"
            if century % 100 in {11, 12, 13}
            else {1: "st", 2: "nd", 3: "rd"}.get(century % 10, "th")
        )
        return f"{century}{suffix} century{era}"
    if precision == 8:
        return f"{year // 10 * 10}s{era}"
    if precision == 9 or month == "00":
        return f"{year}{era}"
    result = f"{year:04}-{month}"
    if precision >= 11 and day != "00":
        result += f"-{day}"
    if value.get("calendarmodel", "").endswith("/Q1985786"):
        result += " (Julian calendar)"
    return result + era


def cultural_support(claims: dict[str, Any], excerpt: str) -> bool:
    """Publication floor, not a substitute for the independent 30-record quality review."""
    stable_attributes = sum(
        bool(claims.get(key))
        for key in ("P149", "P135", "P2348", "P101", "P921", "P571", "P1619", "P84")
    )
    if stable_attributes >= 2:
        return True
    if len(excerpt.split()) < 50:
        return False
    families = (
        r"\b\d{3,4}\b|\bcentur(?:y|ies)\b",
        r"\b(?:architect\w*|built|designed|gothic|baroque|neoclassical|listed|restor\w*)\b",
        r"\b(?:collections?|exhibit\w*|paintings?|artefacts?|artifacts?|archives?)\b",
        r"\b(?:royal|palace|estate|monastery|military|battle|war|medieval|roman)\b",
        r"\b(?:woodland|gardens?|lake|deer|wetland|river|landscap\w*|habitat|wildlife)\b",
    )
    return sum(bool(re.search(pattern, excerpt, re.I)) for pattern in families) >= 2


class Gone(ValueError):
    """The source says the place was demolished, dissolved or abolished."""


DESTROYED = "Q19860854"  # "destroyed building or structure"
# Types meaning there is nothing to visit: never built, abandoned or a lost settlement
# (live: Garden Bridge, a cancelled footbridge; Biota!, an abandoned aquarium project).
# "Unfinished building" is not one: Westminster Cathedral carries it for its interior.
NOT_STANDING = frozenset(
    {
        DESTROYED,
        "Q44665130",  # proposed bridge
        "Q21514702",  # abandoned project
        "Q22674925",  # former settlement
    }
)
# Types that describe no single site. A place typed only with these is not a stop
# (live: Londinium, "Roman city", was planned as a stop). Museums that are also
# charities or public bodies keep their museum type and stay.
NOT_A_SITE = frozenset(
    {
        "Q2202509",  # Roman city
        "Q22674925",  # former settlement
        "Q2668072",  # collection
        "Q7328910",  # art collection
        "Q43229",  # organization
        "Q106668099",  # corporate body
        "Q163740",  # nonprofit organization
        "Q708676",  # charitable organization
        "Q4830453",  # business
        "Q2085381",  # publishing house
        "Q109729298",  # art dealer
        "Q170584",  # project
        "Q21514702",  # abandoned project
        "Q955824",  # learned society
        "Q327333",  # government agency
        "Q3343298",  # non-departmental public body
        "Q589282",  # ward or electoral division of the United Kingdom
        "Q5162904",  # conservation area
        # Events are not places to visit (live: the London Marathon, seeded from a
        # travel-guide listing, was planned as a stop).
        "Q1656682",  # event
        "Q16510064",  # sporting event
        "Q18608583",  # recurring sporting event
        "Q40244",  # marathon
        "Q15275719",  # recurring event
        "Q132241",  # festival
    }
)


def gone(entity: dict[str, Any]) -> bool:
    """A route must not send people to a place that no longer stands.

    Live: Palace of Whitehall and Baynard's Castle were offered as royal stops. P576
    (dissolved/demolished) alone is too broad: for listed churches it dates the
    dissolved institution (Temple Church, The Charterhouse), so a heritage listing
    keeps a place unless its type says the structure was destroyed (Baynard's Castle
    is a scheduled monument of buried remains).
    """
    types = set(entity_ids(entity, "P31"))
    if types & NOT_STANDING or (types and types <= NOT_A_SITE):
        return True
    return bool(statement_values(entity, "P576")) and not statement_values(entity, "P1435")


def current_coordinates(entity: dict[str, Any], *, precise: bool = False) -> dict[str, Any]:
    """Exclude expired location statements and prefer the current preferred coordinate."""
    as_of = datetime.fromisoformat(entity["modified"].replace("Z", "+00:00")).date()
    coordinates: list[tuple[str, dict[str, Any]]] = []
    for claim in entity.get("claims", {}).get("P625", []):
        rank = claim.get("rank", "normal")
        qualifiers = claim.get("qualifiers", {})
        if rank == "deprecated" or qualifiers.get("P582"):
            continue
        if qualifiers.get("P580"):
            starts = [
                exact_wikidata_date(snak.get("datavalue", {}).get("value"))
                for snak in qualifiers["P580"]
            ]
            if not all(start is not None and start <= as_of for start in starts):
                continue
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("globe", "").endswith("/Q2"):
            coordinates.append((rank, value))
    preferred = [value for rank, value in coordinates if rank == "preferred"]
    values = preferred or [value for _, value in coordinates]
    if not values:
        raise ValueError("Missing terrestrial coordinates for the current site")
    if precise and any(
        abs(values[0]["latitude"] - value["latitude"]) > 0.003
        or abs(values[0]["longitude"] - value["longitude"]) > 0.004
        for value in values[1:]
    ):
        raise ValueError("Conflicting current coordinates for the visitor site")
    return values[0]


def normalize(
    entity: dict[str, Any],
    kind: str,
    category: str,
    labels: dict[str, str],
    page: dict[str, Any] | None,
    *,
    country_codes: dict[str, str] | None = None,
) -> Candidate:
    qid = entity["id"]
    if kind == "destination" and qid != "Q84" and "Q46" not in entity_ids(entity, "P30"):
        raise ValueError("Destination lacks an explicit European-continent assertion")
    name = entity.get("labels", {}).get("en", {}).get("value", "")
    if kind == "place" and gone(entity):
        raise Gone("No place to visit (Wikidata P576, or a destroyed/unbuilt/non-site type)")
    coord = current_coordinates(entity, precise=kind == "place")
    description = entity.get("descriptions", {}).get("en", {}).get("value", "")
    claims: dict[str, Any] = {"name": name, "coordinates": coord, "category": category}
    pointers = {
        "name": "labels/en",
        "coordinates": "claims/P625",
        "category": "discovery/type-path",
    }
    if description:
        claims["description"] = description
        pointers["description"] = "descriptions/en"
    aliases = [a["value"] for a in entity.get("aliases", {}).get("en", [])][:20]
    if aliases:
        claims["aliases"] = aliases
        pointers["aliases"] = "aliases/en"
    popularity = min(len(entity.get("sitelinks", {})), 10000)
    claims["sitelinks"] = popularity
    pointers["sitelinks"] = "sitelinks/count"
    images = [v for v in statement_values(entity, "P18") if isinstance(v, str)]
    image_file = images[0][:255] if images else None
    if image_file:
        claims["image"] = image_file
        pointers["image"] = "claims/P18"
    tags = []
    for prop, tag_kind in {"P31": "type", **PROPERTIES}.items():
        for ref in entity_ids(entity, prop):
            if ref in labels:
                tags.append(
                    {"kind": tag_kind, "external_id": ref, "label": labels[ref], "key": prop}
                )
        values = [
            {"id": ref, "label": labels[ref]} for ref in entity_ids(entity, prop) if ref in labels
        ]
        if values:
            claims[prop] = values
            pointers[prop] = f"claims/{prop}"
    for prop in ("P571", "P1619", "P3999", "P84"):
        values = statement_values(entity, prop)
        if values:
            claims[prop] = values
            pointers[prop] = f"claims/{prop}"
    official = [
        url for value in statement_values(entity, "P856") if (url := safe_official_url(value))
    ]
    if official:
        claims["official_websites"] = official[:3]
        pointers["official_websites"] = "claims/P856"
    countries = entity_ids(entity, "P17")
    if countries:
        claims["countries"] = countries
        pointers["countries"] = "claims/P17"
    if entity_ids(entity, "P30"):
        claims["continents"] = entity_ids(entity, "P30")
        pointers["continents"] = "claims/P30"
    revision = str(entity["lastrevid"])
    source = SourceData(
        provider="wikidata",
        external_id=qid,
        revision=revision,
        url=f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json?revision={revision}",
        modified_at=datetime.fromisoformat(entity["modified"].replace("Z", "+00:00")),
        licence="CC0-1.0",
        licence_url=CC0,
        attribution={
            "title": name,
            "url": f"https://www.wikidata.org/wiki/{qid}",
            "credit": "Wikidata contributors",
            "modified": False,
        },
        permissions={"display": True, "cache": True, "embed": True, "redistribute": True},
        claims=claims,
        pointers=pointers,
    )
    sources = [source]
    if page and "missing" not in page and "disambiguation" not in page.get("pageprops", {}):
        revisions = page.get("revisions", [])
        extract = page.get("extract", "").strip()
        if revisions and extract and page.get("lastrevid") == revisions[0]["revid"]:
            # Keep complete leading sentences under a bounded word budget. No generated facts.
            sentences = re.split(r"(?<=[.!?])\s+", extract.replace("\n", " "))
            kept: list[str] = []
            for sentence in sentences:
                if len((" ".join(kept + [sentence])).split()) > 220:
                    break
                kept.append(sentence)
            text = " ".join(kept)
            if text:
                rev = str(revisions[0]["revid"])
                title = page["title"]
                sources.append(
                    SourceData(
                        provider="wikipedia",
                        external_id=f"en:{page['pageid']}",
                        revision=rev,
                        url=page_revision_url(title, rev),
                        modified_at=datetime.fromisoformat(
                            revisions[0]["timestamp"].replace("Z", "+00:00")
                        ),
                        licence="CC-BY-SA-4.0",
                        licence_url=CCBYSA,
                        attribution={
                            "title": title,
                            "credit": "Wikipedia contributors",
                            "history_url": (
                                "https://en.wikipedia.org/w/index.php?"
                                f"curid={page['pageid']}&action=history"
                            ),
                            "revision_url": page_revision_url(title, rev),
                            "modified": True,
                            "modification": "Plain-text lead excerpt, shortened and chunked",
                        },
                        permissions={
                            "display": True,
                            "cache": True,
                            "embed": True,
                            "redistribute": True,
                        },
                        claims={"excerpt": text},
                        pointers={"excerpt": f"page/{page['pageid']}/lead"},
                    )
                )
    country_code = (
        "GB"
        if qid == "Q84" or kind == "place"
        else (country_codes or {}).get(
            countries[0] if countries else "",
            "ZZ",
        )
    )
    return Candidate(
        qid=qid,
        kind=kind,
        category=category,
        name=name,
        latitude=coord["latitude"],
        longitude=coord["longitude"],
        country_code=country_code,
        timezone="Europe/London" if qid == "Q84" or kind == "place" else "Etc/UTC",
        sources=sources,
        tags=tags,
        popularity=popularity,
        image_file=image_file,
    )


def document_parts(candidate: Candidate) -> list[tuple[str, int, str]]:
    """Only selected stable descriptive assertions; never hours, prices or inventory."""
    wd = candidate.sources[0].claims
    lines = [(candidate.name, 0, "name")]
    if wd.get("description"):
        lines.append((str(wd["description"]), 0, "description"))
    for prop, label in {
        "P149": "Architecture",
        "P135": "Movement",
        "P2348": "Period",
        "P101": "Field",
        "P921": "Subject",
    }.items():
        if wd.get(prop):
            lines.append((label + ": " + ", ".join(v["label"] for v in wd[prop]), 0, prop))
    if wd.get("P571"):
        dates = [date for value in wd["P571"] if (date := format_source_date(value))]
        # Preserve source date precision; do not invent month/day for year-only values.
        if dates:
            lines.append(("Inception: " + ", ".join(dates), 0, "P571"))
    for index, source in enumerate(candidate.sources):
        if source.provider == "wikipedia":
            lines.append((source.claims["excerpt"], index, "excerpt"))
    return lines


def document_text(candidate: Candidate) -> str:
    return "\n".join(value for value, _, _ in document_parts(candidate))
