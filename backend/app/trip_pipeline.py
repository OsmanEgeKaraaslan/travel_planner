"""Understand → retrieve → select → (verify & schedule) → narrate for live trip requests.

Three model calls with strict JSON shapes. Everything between them is deterministic:
catalogue retrieval through the normal eligibility filters, planning, real legs and
meal breaks. Model output never becomes a place, time, price or permission by itself.
"""

import re
import time as time_module
import uuid
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.knowledge import Area, EntityTag, GuideListing, SourceAssertion, SourceRecord
from app.models import Destination, Place
from app.provider_http import Guard, ProviderFault
from app.refinement import FILL_MIN_POPULARITY, FILL_RADIUS_M, FILL_SKIP, GUIDE_BONUS, _metres
from app.search import eligible_sql
from app.search_contracts import PlaceSearch
from app.trip_bounds import Bounds, reach_metres, resolve
from app.trip_contracts import (
    CATALOGUE,
    NARRATE_SCHEMA,
    PROPOSE_SCHEMA,
    SELECT_SCHEMA,
    UNDERSTAND_SCHEMA,
    Need,
    TripRequest,
)

# Places scanned for spares: more than the eligible catalogue holds (about 1,100).
SPARE_SCAN = 5000
# Picks per day offered to the planner; it keeps what fits (at most six visits a day).
PACE_STOPS = {"slow": 4, "normal": 5, "fast": 6}
CATEGORY_WORDS = {
    "tourist_attraction": "tourist attraction",
    "street": "shopping street",
    "theatre": "theatre",
    "monument": "monument",
    "palace": "palace",
    "bridge": "bridge",
    "historic_building": "historic building",
    "church": "church",
    "park": "park",
    "garden": "garden",
    "square": "square",
    "market": "market",
    "tower": "tower",
    "castle": "castle",
    "museum": "museum",
    "neighborhood": "neighbourhood",
    "archaeological_site": "archaeological site",
}

# Interest words that name catalogue categories. "Bridges" must surface Tower Bridge:
# the text search alone matched seven minor bridges and missed it (checked live).
INTEREST_CATEGORIES = {
    "bridge": ("bridge",),
    "castle": ("castle",),
    "palace": ("palace",),
    "royal": ("palace", "castle"),
    "church": ("church",),
    "cathedral": ("church",),
    "abbey": ("church",),
    "market": ("market",),
    "shop": ("street", "market"),  # shopping streets and markets; single shops are not
    "district": ("neighborhood",),
    "theatre": ("theatre",),
    "theater": ("theatre",),
    "concert": ("theatre",),
    "opera": ("theatre",),
    "music": ("theatre",),
    "shakespeare": ("theatre",),
    "neighbourhood": ("neighborhood",),
    "neighborhood": ("neighborhood",),
    "museum": ("museum",),
    "gallery": ("museum",),
    "park": ("park",),
    "garden": ("garden",),
    "square": ("square",),
    "tower": ("tower",),
    "monument": ("monument",),
    "memorial": ("monument",),
    "statue": ("monument",),
    "landmark": ("tourist_attraction", "monument", "tower", "bridge", "palace"),
    "photo": ("tourist_attraction", "monument", "tower", "bridge", "palace"),
    "instagram": ("tourist_attraction", "monument", "tower", "bridge", "palace"),
    "sight": ("tourist_attraction", "monument", "tower", "bridge", "palace"),
    "highlight": ("tourist_attraction", "monument", "tower", "bridge", "palace"),
}


# Words too general to find places by mention.
VAGUE_WORDS = frozenset(
    {
        "things",
        "stuff",
        "places",
        "place",
        "spots",
        "spot",
        "london",
        "famous",
        "best",
        "activities",
        "activity",
        "with",
        "from",
        "into",
        "about",
        "some",
        "very",
        "most",
        "sightseeing",
        "trip",
        "tour",
        "visit",
        "visits",
        "interesting",
        "nice",
        "good",
        "kids",
        "children",
        "child",
        "family",
        "families",
        "people",
        "friends",
        "highlights",
        "highlight",
        "sights",
    }
)


# Words too broad to search on their own ("Roman history" still searches "roman").
GENERIC_WORDS = frozenset(
    {"history", "historic", "historical", "culture", "cultural", "art", "arts", "architecture"}
)
MATCH_RANK = 8
# Wikidata types of places that are not worth a filler visit even when the travel guide
# lists them (live: the London Stock Exchange and LSE got 70 minutes each, Aldwych tube
# station and 30 St Mary Axe were offered "if time allows"). The model may still choose
# such a place, e.g. The Shard, an office building with a viewing gallery.
NOT_A_FILLER = re.compile(
    r"universit|educational|higher education|research institute|stock exchange|station|"
    r"office building|skyscraper|headquarters|government|ministry|embassy|business|"
    r"television tower|telecommunications|"
    r"company|organi[sz]ation|team|club|society|publisher|wax museum|stadium|"
    r"cricket field|sports venue|arena|cinema|movie theat",
    re.IGNORECASE,
)
# Types of places that are no visit even when the model proposes them (scenario runs:
# the London Stock Exchange for Jewish heritage, the LSE as literary London, the Reform
# Club). Stadiums and team grounds stay possible picks for sports fans.
NOT_A_STOP = re.compile(
    r"stock exchange|universit|higher education|research institute|learned society|"
    r"mathematical society|gentlemen's club|private members|publisher|headquarters|"
    r"government|ministry|embassy",
    re.IGNORECASE,
)
# Words of a disliked theme that say nothing about a place on their own.
THEME_STOP_WORDS = frozenset(
    {"tourist", "trap", "anything", "everything", "boring", "crowd", "busy", "loud", "big"}
)


def stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses")):
        return word[:-2]
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def mention_words(interest: str) -> list[str]:
    """Content words of an interest (letters only, so they are safe in ILIKE patterns)."""
    words = re.findall(r"[a-z]{4,}", interest.casefold())
    return [stem(w) for w in words if w not in VAGUE_WORDS][:3]


def theme_words(theme: str) -> list[str]:
    """Words that must all describe a place for it to fit a theme ("modern art")."""
    words = re.findall(r"[a-z]{3,}", theme.casefold())
    return [
        stem(w)
        for w in words
        if w not in VAGUE_WORDS and stem(w) not in THEME_STOP_WORDS and w != "the"
    ][:3]


# Words a description may use for the same dislike (scenario runs: "not modern art"
# still planned the Saatchi Gallery, described as contemporary art).
THEME_SYNONYMS = {"modern": ("modern", "contemporary"), "contemporary": ("contemporary", "modern")}


def describes(text: str, words: list[str]) -> bool:
    """Every word starts some word of the text ("cemetery" ~ "cemeteries")."""
    tokens = re.findall(r"[a-z]+", text.casefold())
    return bool(words) and all(
        any(t.startswith(s) for t in tokens for s in THEME_SYNONYMS.get(w, (w,))) for w in words
    )


def place_text(candidate: dict[str, Any], types: list[str]) -> str:
    """What a place is: its name, Wikidata types and the start of its description."""
    return " ".join([str(candidate.get("name", "")), *types, str(candidate.get("about", ""))[:160]])


def entry(hit: Any) -> dict[str, Any]:
    """A retrieved search hit as a planning candidate with its first cited excerpt."""
    excerpt = hit.evidence[0].text if hit.evidence else ""
    return {
        "id": str(hit.id),
        "name": hit.name,
        "category": hit.category,
        "latitude": hit.latitude,
        "longitude": hit.longitude,
        "about": " ".join(excerpt.split())[:420],
        "citations": [c.model_dump(mode="json") for e in hit.evidence[:1] for c in e.citations][:3],
    }


WHEELCHAIR = re.compile(r"wheel ?chair|tekerlekli sandalye", re.IGNORECASE)
CHILDREN = re.compile(
    r"\b(kids?|children|child|sons?|daughters?|toddlers?|bab(?:y|ies)|çocu\w*)\b",
    re.IGNORECASE,
)
NO_WHEELCHAIR = re.compile(
    r"\b(?:no (?:one needs a |one uses a )?|(?:do not|don't|does not|doesn't) (?:use|need) (?:a )?)"
    r"wheel ?chair\b",
    re.IGNORECASE,
)
NO_CHILDREN = re.compile(
    r"\b(?:no (?:kids?|children)|without (?:kids?|children)|"
    r"(?:child|kids?|children) (?:is|are) (?:not|no longer) coming)\b",
    re.IGNORECASE,
)


MONTH_NAMES = {
    **{
        name: n
        for n, names in enumerate(
            [
                ("january", "jan", "ocak"),
                ("february", "feb", "şubat", "subat"),
                ("march", "mar", "mart"),
                ("april", "apr", "nisan"),
                ("may", "mayıs", "mayis"),
                ("june", "jun", "haziran"),
                ("july", "jul", "temmuz"),
                ("august", "aug", "ağustos", "agustos"),
                ("september", "sep", "sept", "eylül", "eylul"),
                ("october", "oct", "ekim"),
                ("november", "nov", "kasım", "kasim"),
                ("december", "dec", "aralık", "aralik"),
            ],
            1,
        )
        for name in names
    }
}
_MONTH = "|".join(sorted(MONTH_NAMES, key=len, reverse=True))
DATE_TEXT = re.compile(
    rf"\b(?:({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
    rf"|(\d{{1,2}})(?:st|nd|rd|th|\.)?\s+(?:of\s+)?({_MONTH})(?=\b|['’]))",
    re.IGNORECASE,
)


def stated_dates(text: str) -> list[tuple[int, int]]:
    """(month, day) pairs written in a message, in order ("April 8", "18 Aralık'tan")."""
    found = []
    for match in DATE_TEXT.finditer(text):
        month = MONTH_NAMES[(match[1] or match[4]).casefold()]
        day = int(match[2] or match[3])
        if 1 <= day <= 31 and (month, day) not in found:
            found.append((month, day))
    return found


FREE_BUDGET = re.compile(
    r"\b(?:free day|free itinerary|free activities only|"
    r"only free (?:places|activities|stops)|no spending)\b",
    re.IGNORECASE,
)
PAID_BUDGET = re.compile(
    r"\b(?:budget|spend(?:ing)?)\s+(?:of\s+|is\s+|up to\s+)?£?\s*\d+\b"
    r"|\b(?:under|up to|at most)\s+£\s*\d+",
    re.IGNORECASE,
)


def backstop(request: TripRequest, texts: list[str]) -> TripRequest:
    """Server checks on the model's reading of safety-relevant needs.

    Live, "our son uses a wheelchair" came back as accessibility "none" with the whole
    message copied into other_needs, so step-free legs and walking limits were
    skipped. Check positive mentions, give explicit corrections in the latest message
    precedence, and drop "other needs" that repeat an entire message.
    """
    said = " ".join(texts)
    latest = texts[-1] if texts else ""
    changes: dict[str, Any] = {}
    budget = next(
        (
            message
            for message in reversed(texts)
            if FREE_BUDGET.search(message) or PAID_BUDGET.search(message)
        ),
        "",
    )
    if FREE_BUDGET.search(budget) and not PAID_BUDGET.search(budget):
        changes["budget_pence"] = 0
    stated = stated_dates(latest)
    iso_dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", latest))
    if len(iso_dates) == 1 and not stated:
        try:
            changes["date_from"] = date.fromisoformat(iso_dates.pop())
        except ValueError:
            pass
    elif (
        request.date_from
        and stated
        and ((request.date_from.month, request.date_from.day) not in stated)
    ):
        # Live: "2 days from April 8" came back as April 10. A date the user wrote wins;
        # the model's year is kept unless that date has passed.
        month, day = stated[0]
        try:
            fixed = request.date_from.replace(month=month, day=day)
        except ValueError:
            fixed = None
        today = datetime.now(ZoneInfo("Europe/London")).date()
        if fixed and fixed < today:
            fixed = fixed.replace(year=today.year + (fixed.replace(year=today.year) < today))
        if fixed:
            changes["date_from"] = fixed
    last = request.last_day_end
    if (
        last
        and request.airport_return_by is None
        and AIRPORT.search(said)
        and re.search(rf"\b0?{last.hour}[:.]{last.minute:02d}", said)
    ):
        # "Must be back at Heathrow by 17:00" came back as sightseeing until 17:00; the
        # transfer to the airport comes first.
        changes["airport_return_by"] = last
        changes["last_day_end"] = _airport_cutoff(last)
    if NO_WHEELCHAIR.search(latest) and not WHEELCHAIR.search(NO_WHEELCHAIR.sub("", latest)):
        if request.accessibility == "wheelchair":
            changes["accessibility"] = "none"
    elif request.accessibility == "none" and WHEELCHAIR.search(NO_WHEELCHAIR.sub("", said)):
        changes["accessibility"] = "wheelchair"
    if NO_CHILDREN.search(latest) and not CHILDREN.search(NO_CHILDREN.sub("", latest)):
        changes["with_children"] = False
    elif not request.with_children and CHILDREN.search(NO_CHILDREN.sub("", said)):
        changes["with_children"] = True
    if request.language == "en" and request.interests:
        # Live: "I have been to Big Ben ... I want to see other popular places" came back
        # as interests "good food" and "photography spots". An English interest none of
        # whose words (by their first five letters) the user wrote is dropped; with none
        # left, the trip is planned for famous landmarks.
        written = {w[:5] for w in re.findall(r"[a-z]{4,}", said.casefold())}
        grounded = [
            i
            for i in request.interests
            if i.casefold() == "famous landmarks"
            or any(w[:5] in written for w in re.findall(r"[a-z]{4,}", i.casefold()))
        ]
        if grounded != request.interests:
            changes["interests"] = grounded or ["famous landmarks"]
    whole = {" ".join(t.split()).casefold() for t in texts if t}
    kept = [n for n in request.other_needs if n.casefold() not in whole and len(n) <= 100]
    if kept != request.other_needs:
        changes["other_needs"] = kept
    return request.model_copy(update=changes) if changes else request


def interest_categories(interests: list[str]) -> list[str]:
    found: list[str] = []
    for interest in interests:
        text = interest.casefold()
        for word, categories in INTEREST_CATEGORIES.items():
            # Word starts only: "bookshops" is not shopping, "street food" not a street.
            if re.search(rf"\b{word}", text):
                found += [c for c in categories if c not in found]
    return found


# Chat plans run 09:00-19:00 unless the user gives hours; stated hours are clamped.
DAY_START, DAY_END = time(9), time(19)
# Only impossible hours are refused: days start 05:00-21:00, end by 23:30, last 2 h+.
EARLIEST_START, LATEST_START = time(5), time(21)
LATEST_END = time(23, 30)
MIN_DAY = timedelta(hours=2)
# A late arrival's first day runs about three hours, until 23:00 at the latest;
# with less than an hour left it is a travel day.
ARRIVAL_EVENING = timedelta(hours=3)
LATEST_EVENING = time(23)
MIN_VISIT = timedelta(hours=1)
# Indoor visits with unchecked hours end by then (most museums and churches close
# around 17:00-18:00); later stops are bridges, squares and other sights seen outside.
INDOOR_UNTIL = time(17)
INDOOR_FROM = time(10)  # most museums and galleries open at 10:00
AIRPORT = re.compile(r"\b(heathrow|gatwick|stansted|luton|airport|havaliman)", re.IGNORECASE)
AIRPORT_TRANSFER = timedelta(minutes=75)
# Heathrow station anchors, separate from the sightseeing catalogue.
# Wikidata Q763293 (T2/T3), Q1592614 (T4) and Q800907 (T5).
HEATHROW_STATIONS = {
    2: (51.47111, -0.45194),
    3: (51.47111, -0.45194),
    4: (51.45889, -0.44611),
    5: (51.4723, -0.4880),
}


def route_point(coords: tuple[float, float]) -> dict[str, float]:
    return {"latitude": coords[0], "longitude": coords[1]}


def _airport_cutoff(deadline: time) -> time:
    minutes = max(
        0, deadline.hour * 60 + deadline.minute - int(AIRPORT_TRANSFER.total_seconds() / 60)
    )
    return time(*divmod(minutes, 60))


def _span(first: time, last: time) -> timedelta:
    return timedelta(hours=last.hour - first.hour, minutes=last.minute - first.minute)


def _later(value: time, by: timedelta, cap: time = LATEST_END) -> time:
    minutes = value.hour * 60 + value.minute + int(by.total_seconds() // 60)
    return min(cap, time(min(23, minutes // 60), minutes % 60 if minutes < 24 * 60 else 59))


def arrival_departure(
    request: TripRequest, first_date: date, days: int, day_start: time, day_end: time
) -> tuple[dict[str, Any], Need | None]:
    """Fit the first and last day around arrival and departure.

    A late arrival becomes an evening programme rather than being ignored (it used to
    be dropped outside 09:00-18:00, and the day was then planned from 09:00); a day
    with under an hour left is a free travel day.
    """
    first, last = request.first_day_start, request.last_day_end
    if request.airport_arrival_at is not None:
        first = max(first or time.min, _later(request.airport_arrival_at, timedelta(hours=2)))
    if request.airport_return_by is not None:
        last = min(last or time.max, _airport_cutoff(request.airport_return_by))
    if first is None and last is None:
        return {}, None
    changes: dict[str, Any] = {}
    done: list[str] = []
    skipped: list[str] = []
    if first:
        if request.day_start is not None:
            first = max(first, day_start)
        evening = day_end
        if request.day_end is None:
            evening = max(day_end, _later(first, ARRIVAL_EVENING, LATEST_EVENING))
        if _span(first, evening) < MIN_VISIT:
            if days > 1:
                first_date, days = first_date + timedelta(days=1), days - 1
                done.append(f"arrival at {first:%H:%M} leaves the first day free")
            else:
                skipped.append(f"arrival at {first:%H:%M} leaves no time to visit")
        elif first != day_start:
            changes["first_day_start"] = f"{first:%H:%M}"
            if _span(first, day_end) < MIN_DAY and evening > day_end:
                changes["first_day_end"] = f"{evening:%H:%M}"
                done.append(
                    f"first day {first:%H:%M}–{evening:%H:%M}, an evening of sights seen "
                    "from outside or places reported open"
                )
            else:
                done.append(f"first day from {first:%H:%M}")
        else:
            done.append(f"first day from {day_start:%H:%M}")
    if last:
        begin = day_start
        if days == 1 and "first_day_start" in changes:
            begin = first or day_start
        if last <= begin or _span(begin, last) < MIN_VISIT:
            if days > 1:
                days -= 1
                done.append(f"departure at {last:%H:%M} leaves the last day free")
            else:
                skipped.append(
                    f"the latest sightseeing time of {last:%H:%M} leaves no viable visit"
                )
        elif last < day_end or ("first_day_end" in changes and days == 1):
            changes["last_day_end"] = f"{last:%H:%M}"
            done.append(f"last day until {last:%H:%M}")
        else:
            done.append(f"last day until {day_end:%H:%M}")
    if skipped:
        if first is not None:
            changes["first_day_start"] = f"{first:%H:%M}"
        if last is not None:
            changes["last_day_end"] = f"{last:%H:%M}"
    changes["date_from"] = first_date.isoformat()
    changes["days"] = days
    detail = ("Planned " + "; ".join(done) + "." if done and not skipped else "") + (
        "No sightseeing time is available: " + "; ".join(skipped) + "." if skipped else ""
    )
    if skipped and request.airport_return_by is not None:
        detail += f" You asked to be back at the airport by {request.airport_return_by:%H:%M}."
    return changes, Need(
        need="Arrival and departure times",
        status="not_applied" if skipped else "applied",
        detail=detail.strip(),
    )


def daily_hours(request: TripRequest) -> tuple[time, time, Need | None]:
    """Each day's sightseeing window, and a need stating what was applied."""
    start = request.day_start
    end = request.day_end
    usable_start = start if start and EARLIEST_START <= start <= LATEST_START else None
    first = usable_start or DAY_START
    usable_end = end if end and end <= LATEST_END and _span(first, end) >= MIN_DAY else None
    last = usable_end or DAY_END
    if _span(first, last) < MIN_DAY:  # a late start with the default end
        last = _later(first, MIN_DAY)
    if not (start or end):
        return first, last, None
    unusable = [
        f"{label} {value:%H:%M}"
        for label, value, usable in (("start", start, usable_start), ("end", end, usable_end))
        if value and not usable
    ]
    detail = f"Each day runs {first:%H:%M}–{last:%H:%M}."
    if unusable:
        detail += (
            " Not applied: "
            + ", ".join(unusable)
            + f" (days start {EARLIEST_START:%H:%M}–{LATEST_START:%H:%M}, end by "
            f"{LATEST_END:%H:%M} and last at least two hours)."
        )
    if last > INDOOR_UNTIL:
        detail += (
            f" After {INDOOR_UNTIL:%H:%M} stops are sights seen from outside or places "
            "whose OpenStreetMap hours show them open, as most venues close by then."
        )
    return (
        first,
        last,
        Need(
            need="Daily hours",
            status="partly" if unusable else "applied",
            detail=detail,
        ),
    )


# Most London museums, galleries and paid attractions close on these days.
HOLIDAY_CLOSURES = ((12, 24), (12, 25), (12, 26), (1, 1))


def holiday_closures(first: date, days: int) -> list[date]:
    """Trip dates on which indoor visits without date-specific hours are not planned."""
    dates = [first + timedelta(days=n) for n in range(days)]
    return [d for d in dates if (d.month, d.day) in HOLIDAY_CLOSURES]


CAREFUL_STOPS = 4


def careful_pace(request: TripRequest) -> bool:
    """Limited walking or accessibility needs: fewer stops, never scaled up."""
    return request.walking in {"low", "very_low"} or request.accessibility != "none"


# Interests that name no particular subject: served from the travel guide's listings.
GENERIC_INTEREST_WORDS = frozenset(
    {
        "landmark",
        "photo",
        "photograph",
        "photography",
        "picture",
        "instagram",
        "sight",
        "classic",
        "iconic",
        "view",
        "highlight",
        "attraction",
    }
)
MIN_POOL = 15


def generic_interest(interest: str) -> bool:
    words = mention_words(interest)
    return not words or all(w in GENERIC_INTEREST_WORDS for w in words)


EXPERIENCE_RADIUS_M = 1500
EXPERIENCE_SKIP = re.compile(
    r"\b(sports? cent|leisure cent|gym|golf|driving range|casino|nightclub|bowling|tennis|"
    r"squash|conference|exhibition cent|ice rink|go-?kart|paintball|bingo|club for members|"
    r"cinema|cineworld|odeon|vue\b|picturehouse|multiplex)",
    re.IGNORECASE,
)
THEATRE = re.compile(r"\b(theatre|theater|playhouse|opera)\b", re.IGNORECASE)
SUMMER_IDEA = re.compile(
    r"\b(?:open[ -]air theatre|outdoor swim\w*|lido|pedal[ -]?boats?|"
    r"boating|swimming in the serpentine|summer[- ]only)\b",
    re.I,
)
WINTER_IDEA = re.compile(r"\b(?:christmas|winter[- ]only|festive market)\b", re.I)
ADULTS_ONLY_IDEA = re.compile(
    r"\b(?:adults? only|over[- ]18s?|18 and (?:over|older)|no (?:kids|children))\b|\b18\+", re.I
)
ACCESS_BARRIER_IDEA = re.compile(
    r"\b(?:not wheelchair accessible|no wheelchair access|stairs only)\b", re.I
)
CULTURAL_PROSE_OPERATIONAL = re.compile(
    r"\b(?:opening hours|last entry|opens? at|clos(?:es|ed) (?:at|on|today)|"
    r"(?:wheelchair|step[- ]free) access(?:ible)?|tickets? (?:are )?available|free admission|"
    r"fare(?:s)?|travel time|minutes? (?:by|away)|you can book|crowd level|no transit data)\b"
    r"|[£€$]\s*\d|\b\d{1,2}:\d{2}\b",
    re.I,
)
EXPERIENCE_GOOD = re.compile(
    r"\b(walk|tour|cruise|boat|river|guard|ceremony|market|show|musical|theatre|concert|"
    r"music|jazz|comedy|opera|ballet|lecture|festival|puppet)",
    re.IGNORECASE,
)
EXPERIENCE_EVENING = re.compile(
    r"\b(show|musical|theatre|concert|jazz|comedy|opera|ballet|night|evening|cruise|pub)",
    re.IGNORECASE,
)


# Words a name may add without naming a different place.
DESCRIPTOR_WORDS = frozenset(
    {"gallery", "museum", "london", "gardens", "garden", "building", "of", "in", "and", "uk"}
)
# Alternates beyond the stop count, per day. Grounded alternates fill days before the
# guide/fame fillers do (live: 10 proposed names for 3 days left 16 slots to fillers such
# as Downing Street and the London Stock Exchange for two Roman-history fans).
PROPOSE_EXTRA_PER_DAY = 3
MAX_PICKS = 26
MIN_GROUNDED = 3  # fewer grounded names than this: complete from the retrieved pool


def name_key(name: str) -> str:
    """A name for matching: case, punctuation, "the" and "St."/"Saint" folded."""
    text = name.casefold().replace("&", " and ").replace("saint ", "st ")
    text = re.sub(r"[^\w\s]", " ", text)
    words = [w for w in text.split() if w != "the"]
    return " ".join(words)


def best_name_match(name: str, hits: list[Any]) -> Any | None:
    """The hit whose name is the proposed name: exact, then contained, then most words.

    Containment needs six characters and may only add descriptive words ("Tate Modern"
    ~ "Tate Modern gallery", "Kew" ~ "Kew Gardens" is too short; "Westminster" never
    becomes "Westminster Abbey").
    """
    key = name_key(name)
    if not key:
        return None
    keys = [(h, name_key(h.name)) for h in {h.id: h for h in hits}.values()]
    exact = [hit for hit, other in keys if other == key]
    if exact:
        return exact[0] if len(exact) == 1 else None
    contained = []
    for hit, other in keys:
        short, long = sorted((key, other), key=len)
        extra = set(long.split()) - set(short.split())
        if len(short) >= 6 and f" {short} " in f" {long} " and extra <= DESCRIPTOR_WORDS:
            contained.append(hit)
    if contained:
        return contained[0] if len(contained) == 1 else None
    words = set(key.split())
    matching = [
        hit
        for hit, other in keys
        if len(words & set(other.split())) / len(words | set(other.split())) >= 0.75
    ]
    return matching[0] if len(matching) == 1 else None


def idea_fits(text: str, when: date, request: TripRequest) -> bool:
    if SUMMER_IDEA.search(text) and when.month not in {5, 6, 7, 8, 9}:
        return False
    if WINTER_IDEA.search(text) and when.month not in {11, 12}:
        return False
    if request.with_children and ADULTS_ONLY_IDEA.search(text):
        return False
    return request.accessibility == "none" or not ACCESS_BARRIER_IDEA.search(text)


def cultural_prose(value: Any, limit: int) -> str:
    """Keep cultural copy separate from computed visiting and transport facts."""
    text = " ".join(str(value or "").split())
    lines = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(line for line in lines if not CULTURAL_PROSE_OPERATIONAL.search(line))[:limit]


def short_text(text: str, limit: int) -> str:
    """Text cut at a word boundary with an ellipsis (not mid-word)."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def guided_fame(entry: dict[str, Any]) -> int:
    return int(entry.get("popularity") or 0) + GUIDE_BONUS * bool(entry.get("guide"))


def day_stops(request: TripRequest) -> int:
    """Visits to aim for each day: the pace's count, more for long days (at most seven).

    Live: a 09:00-21:30 day kept five stops and left 16:47-18:30 and the evening empty.
    """
    if careful_pace(request):
        # Live: a couple in their late seventies who "can't walk far" got seven stops a
        # day; the model alone gave them two plus a drive and afternoon tea.
        return CAREFUL_STOPS
    base = PACE_STOPS["slow" if request.with_children else request.pace]
    start, end, _ = daily_hours(request)
    hours = (end.hour * 60 + end.minute - start.hour * 60 - start.minute) / 60
    return min(7, max(base, round(base * hours / 10)))


def runs_into_evening(request: TripRequest) -> bool:
    return daily_hours(request)[1] > INDOOR_UNTIL


UNDERSTAND = """Extract a London trip request from the user's messages as JSON.
Use only what the user said; never invent preferences. Today is {today}.
intent: plan for trips, itineraries or recommendations of places/food; question for factual
questions; out_of_scope when nothing concerns London. Put non-London destinations in
unsupported_places. Resolve relative dates against today; null when no date is given.
days: sightseeing days (arrive Dec 10, leave Dec 12 -> 3). first_day_start/last_day_end:
earliest/latest sightseeing time implied by arrival/departure (about 2 h after landing at a
London airport, 3 h before a flight (2 h at London City Airport), 1 h before a time the
user must be back at a London airport or station); null otherwise. day_start/day_end:
daily sightseeing hours only when the user states or implies them ("we sleep in" -> 10:30,
"early starts" -> 08:00, "I start at 7am" -> 07:00, "out until late"/"evenings too" -> 21:30); null
otherwise. If the latest user message explicitly accepts a substitute for a required stop,
replace that stop in must_see and preserve the other constraints. interests: short phrases
in the user's own words, such as "royal history",
"gothic churches", "gardens"; only what the user asked for (never add food, photography,
shopping or other themes the user did not mention). A wish for popular, famous or main
sights is the interest "famous landmarks". must_see: place names the user insists on.
airport_arrival_at and airport_return_by: copy the user's raw local airport arrival time
and time they must be at the airport, without adding or subtracting buffers.
arrival_heathrow_terminal / return_heathrow_terminal: the explicitly stated Heathrow terminal
number for the corresponding transfer. Never guess a terminal from an airport or airline name.
max_walk_m_day and max_walk_m_leg: explicit numeric maximum walking distances in metres,
or null. Convert kilometres to metres; distinguish a daily total from a per-leg maximum.
For a strict "under" limit use the greatest whole number of metres strictly below it.
travel_mode: "walk" for walking only, "transit" when public transport is required,
"unsupported" if only taxis or another unsupported mode is requested; otherwise null.
reject_travel_estimates: true only if the user explicitly asks to exclude estimated travel.
budget_pence: explicit hard trip-wide budget in GBP, converted to pence; otherwise null.
visited: places the user says they have already seen or been to (never in must_see); a
part of London they have seen ("I've seen Westminster", "the West End") goes to
avoid_areas instead. A sports team the user supports is an interest ("Arsenal fan" ->
"Arsenal football club"). avoid_places: specific places the user does not want,
including examples they give ("no tourist traps like Madame Tussauds" -> "Madame
Tussauds"). avoid_themes: kinds of places or subjects the user dislikes, in their words
("modern art leaves me cold" -> "modern art", "skip anything royal" -> "royal").
avoid_categories only from the allowed values, and only when the user rejects the whole
category ("no museums"); a narrower dislike ("history museums") is an avoid_theme.
base: the London area where the user stays ("my friend's flat in Walthamstow" ->
"Walthamstow"), null otherwise; max_travel_minutes: the longest journey from there they
accept ("no more than an hour" -> 60), null otherwise. areas: parts of London to keep the
whole trip within ("only West London" -> "West London", "I want to see Camden" is a
must_see, not an area); avoid_areas: parts of London not to visit ("nothing in the City
or around Westminster" -> "City of London", "Westminster"). accessibility wheelchair when
anyone uses a wheelchair; walking keen when they want to walk a lot, low when the user or
anyone travelling with them dislikes or struggles with long walks, very_low when barely able.
Write interests, must_see, visited, avoid_places, avoid_themes, base, areas, avoid_areas
and other_needs in English whatever language the user writes
in (translate; use the usual English names of places, e.g. "Londra Kulesi" -> "Tower of
London"), and set language to the ISO 639-1 code of the user's messages (tr, en, ...).
cuisines: kinds of food the user wants to try ("British and Chinese food" -> british,
chinese). Needs captured by these fields must not be repeated in other_needs.
other_needs: every remaining need in the user's own words (e.g. "avoid crowds")."""

SELECT = """Choose and order London stops from the numbered candidates only, as JSON.
Pick about {count} stops in total for {days} day(s). Match the user's interests first:
`matches` lists the interests a candidate was found for. Give every specific interest
(e.g. Roman history, Gothic churches, modern art) at least one or two matching stops when
any are listed, even if less famous, and prefer them to famous places that match nothing
the user said. `travel_guide` marks places Wikivoyage's London guide lists as worth
seeing: for general wishes (highlights, famous landmarks, photos) and to fill a day choose
those; a place the guide does not list only when it matches a specific interest;
famous places (higher popularity) only when they fit or the user wants landmarks/photos,
so different travellers do not all get the same postcard list. Never choose an avoided
category. Include every must_see candidate. For each pick give a short reason tied to the
user's own words and `minutes`: a realistic time on site for this traveller in this season
(an exterior-only photo stop such as Big Ben or a bridge is 15-25; major museums 120-180;
large parks 45-60; palaces whose interiors are closed are photo stops). Skip places a
visitor cannot enter or usefully see from outside when the `about` text says so (private
homes, offices, government venues, places that no longer stand) unless the user asks for
them. Do not add places that are not listed."""

PROPOSE = """Suggest London stops for this trip as JSON, from your own knowledge of London.
Give about {count} stops in total for {days} day(s) ({dates}), then {extra} alternates that
also suit this traveller, in order of fit. Use each place's usual English name ("Tower of
London", "Cutty Sark"); never the same site twice. Match the user's interests first: for
each specific interest (e.g. war history, Roman London, modern art) begin with the places
most dedicated to it, and give it at least one stop per day where London has enough;
general wishes ("famous landmarks") fill the rest with the places visitors value most,
not merely the most famous names. Never suggest a place in `visited`: the user has seen
it, so offer other places of the same appeal. Never suggest a place in `avoid_places` or
one that fits `avoid_themes`. Keep every stop within `areas` when given, away from
`avoid_areas`, and within `max_travel_minutes` by public transport of `base`. A reason must
be true of the place itself: when nothing in London fits a wish, leave the wish out rather
than stretch a reason (a church is not a Hindu temple; Chelsea Bridge is not Chelsea
Football Club).
Choose places a visitor can enter, or that are worth seeing from outside (bridges, squares,
viewpoints, markets);
avoid offices, private homes, stations and buildings closed to the public unless the user
asks for them. Respect avoided categories, the user's pace and walking, and the season.
`catalogue_finds` are verified places that match the user's specific interests; include
those that fit. For each stop give a short `reason` tied to the user's words and realistic
`minutes` on site for this traveller in this season (photo stops 15-25, large museums
120-180, parks 45-60). Only place names are used: anything else in a name is ignored."""

NARRATE = """Explain this London plan to the user as JSON. Be brief. For each numbered stop
write `why` (at most 30 words linking the stop to the user's words, using only the selection reason
and the numbered source excerpts) and, only when an excerpt supports it, a `photo_tip`
(e.g. a facade, view or bridge). Cite the excerpt numbers you used in `sources`. Never state
opening hours, prices, accessibility, crowd levels or travel times as facts. `overview`: two
or three sentences. For each numbered need write one practical `note` consistent with its
status; for not_verifiable needs give honest advice instead of a promise."""


class TripPipeline:
    def __init__(self, service: Any):
        self.service = service
        self._areas: list[dict[str, Any]] | None = None

    # ---- shared helpers -------------------------------------------------------------
    def london(self) -> uuid.UUID | None:
        with self.service.sessions() as db:
            value = db.scalar(
                select(Destination.id).where(
                    Destination.slug == "q84", Destination.status == "active"
                )
            )
            return value if isinstance(value, uuid.UUID) else None

    def call(
        self,
        guard: Guard,
        state: Mapping[str, Any],
        instruction: str,
        data: dict[str, Any],
        schema: dict[str, Any],
        max_output: int,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        from app.agent import RUN_INPUT_BOUND  # Local import: agent imports this module.

        for attempt in range(2):
            try:
                answer, used_in, used_out = self.service.model.structured(
                    guard,
                    instruction,
                    data,
                    schema,
                    RUN_INPUT_BOUND["gemini"] - state["input_tokens"],
                    6000 - state["output_tokens"],
                    max_output=max_output,
                )
                break
            except ProviderFault as exc:
                # One retry for a transient provider failure (live: a single Gemini 503
                # ended a whole plan); budgets and call caps still apply to the retry.
                if attempt or exc.code not in {"PROVIDER_UNAVAILABLE", "TIMEOUT"}:
                    raise
                time_module.sleep(1.5)
        return answer, {"input_tokens": used_in, "output_tokens": used_out}

    # ---- 1. understand --------------------------------------------------------------
    def understand(
        self, guard: Guard, messages: list[dict[str, str]], state: Mapping[str, Any]
    ) -> tuple[TripRequest, dict[str, int]]:
        today = datetime.now(ZoneInfo("Europe/London")).date()
        answer, usage = self.call(
            guard,
            state,
            UNDERSTAND.format(today=today.isoformat()),
            {"messages": messages[-6:]},
            UNDERSTAND_SCHEMA,
            900,
        )
        try:
            request = TripRequest.model_validate(answer)
        except ValidationError as exc:
            raise ProviderFault("INVALID_MODEL_ACTION") from exc
        return backstop(request, [m.get("content", "") for m in messages[-6:]]), usage

    # ---- 2. retrieve ----------------------------------------------------------------
    def retrieve(
        self, request: TripRequest, london: uuid.UUID
    ) -> tuple[list[dict[str, Any]], dict[str, str | None]]:
        avoid = [c for c in request.avoid_categories if c in CATALOGUE]
        search = self.service.tools.search
        found: dict[str, dict[str, Any]] = {}
        relevance: dict[str, int] = {}

        def run(query: str, limit: int, categories: list[str] | None = None) -> list[Any]:
            try:
                return list(
                    search.search(
                        PlaceSearch(
                            query=query,
                            destination_id=london,
                            limit=limit,
                            categories=categories or [],
                            exclude_categories=[] if categories else avoid,
                        )
                    ).results
                )
            except (ValueError, ValidationError, OperationalError):
                # A search past its 1.5 s bound is skipped, not fatal (live: a cold
                # start timed out one search and failed a whole three-day plan).
                return []

        matches: dict[str, list[str]] = {}

        def keep(hit: Any, rank: int | None, interest: str | None = None) -> None:
            key = str(hit.id)
            if key not in found:
                found[key] = entry(hit)
            if rank is not None:
                relevance[key] = min(relevance.get(key, 99), rank)
            if interest and interest not in matches.setdefault(key, []):
                matches[key].append(interest)

        must_see: dict[str, str | None] = {}
        for name in request.must_see:
            hits = run(name, 5)
            # Close wordings count as well (scenario runs: "Wimbledon Tennis Museum" for
            # the Wimbledon Lawn Tennis Museum went unmatched and the day left Wimbledon).
            match = best_name_match(name, hits) or self.alias_match(name, hits)
            must_see[name] = str(match.id) if match else None
            if match:
                keep(match, 0)
        for term in request.interests or ["famous landmarks"]:
            for rank, hit in enumerate(run(term, 20)):
                # The top hits of an interest's own search count as matching it.
                keep(hit, rank, term if rank < MATCH_RANK else None)
            words = mention_words(term)
            if len(words) > 1:
                # A specific word alone as well: live, "Roman history" found Secretum and
                # the Queen's House, while "roman" finds the Roman baths and amphitheatre.
                for word in [w for w in words if w not in GENERIC_WORDS][:2]:
                    for rank, hit in enumerate(run(word, 10)):
                        keep(hit, rank, term if rank < MATCH_RANK else None)
        for category, word in CATEGORY_WORDS.items():
            if category not in avoid:
                for hit in run(word, 8, [category]):
                    keep(hit, None)
        # The best-known eligible places in categories the interests name, ranked by
        # popularity and treated as relevant matches.
        # Also the best-known places whose sources mention the interest ("castles" finds
        # the Tower of London, catalogued as a museum; live, the castle category held
        # only minor castles).
        lists: list[tuple[str | None, list[Any]]] = [
            (None, self.famous(london, 6, category=c))
            for c in interest_categories(request.interests)
        ]
        for interest in request.interests:
            words = mention_words(interest)
            if words:
                lists.append((interest, self.famous(london, 6, mention=words)))
        for source, rows in lists:
            for rank, row in enumerate(r for r in rows if r["category"] not in avoid):
                key = str(row["entity_id"])
                if key not in found:
                    hit = self.resolve(row, run)
                    if hit is None:
                        continue
                    keep(hit, None)
                relevance[key] = min(relevance.get(key, 99), rank)
                if source and source not in matches.setdefault(key, []):
                    matches[key].append(source)
        with self.service.sessions() as db:
            rows = db.execute(
                select(Place.id, Place.popularity, Place.image).where(
                    Place.id.in_([uuid.UUID(k) for k in found])
                )
            ).all()
        for place_id, popularity, image in rows:
            found[str(place_id)]["popularity"] = popularity
            found[str(place_id)]["image"] = image
        for key, interests in matches.items():
            if key in found:
                found[key]["matches"] = interests
        for key, note in self.guide_notes(list(found)).items():
            found[key]["guide"] = True
            found[key]["guide_note"] = note
        pinned = [i for i in must_see.values() if i]
        matched = sorted(
            (k for k in relevance if k not in pinned),
            # Relevance in bands of five, then popularity: among similarly relevant
            # matches the well-known one wins (live: "bridges" ranked obscure suburban
            # bridges above Tower Bridge).
            key=lambda k: (relevance[k] // 5, -guided_fame(found[k])),
        )
        # The travel guide decides what is worth a visit; Wikidata and Wikipedia verify
        # and describe it. Places the guide does not list stay only when a specific
        # interest found them (Roman sites, Dickens); general requests ("highlights",
        # "famous landmarks", photos) and unmatched candidates come from the guide.
        guided = any(f.get("guide") for f in found.values())
        generic = {t for t in request.interests if generic_interest(t)}

        def specific(key: str) -> bool:
            return any(m not in generic for m in matches.get(key, []))

        def allowed(key: str) -> bool:
            return not guided or bool(found[key].get("guide")) or specific(key)

        matched = [k for k in matched if allowed(k)]
        popular = sorted(
            (
                k
                for k in found
                if k not in relevance and k not in pinned and (not guided or found[k].get("guide"))
            ),
            key=lambda k: -guided_fame(found[k]),
        )
        order = pinned + matched[:18]
        order += [k for k in popular if k not in order]
        if len(order) < MIN_POOL:
            # A thin guide pool (or none, as in tests) is topped up by fame as before.
            rest = sorted(
                (k for k in found if k not in order and k not in pinned),
                key=lambda k: (k not in relevance, -guided_fame(found[k])),
            )
            order += rest[: MIN_POOL - len(order)]
        return [found[k] for k in order[:30]], must_see

    def visited(self, request: TripRequest, london: uuid.UUID) -> dict[str, str | None]:
        """Catalogue places the user has already seen, by name (None when not found)."""
        return self.named_places(request.visited, london)

    def avoided(self, request: TripRequest, london: uuid.UUID) -> dict[str, str | None]:
        """Catalogue places the user does not want, by name (None when not found)."""
        return self.named_places(request.avoid_places, london)

    def named_places(self, names: list[str], london: uuid.UUID) -> dict[str, str | None]:
        """Catalogue places by the names a user wrote (None when not found).

        A name matches a hit whose name contains it or is contained in it ("St Paul" ~
        "St Paul's Cathedral"); the Wikidata aliases are tried as well ("Big Ben").
        """
        search = self.service.tools.search
        found: dict[str, str | None] = {}
        for name in names:
            try:
                hits = list(
                    search.search(PlaceSearch(query=name, destination_id=london, limit=5)).results
                )
            except (ValueError, ValidationError, OperationalError):
                hits = []
            key = name_key(name)
            match = next(
                (h for h in hits if key and (key in name_key(h.name) or name_key(h.name) in key)),
                None,
            ) or self.alias_match(name, hits)
            found[name] = str(match.id) if match else None
        return found

    def area_rows(self) -> list[dict[str, Any]]:
        """Wikidata London areas (loaded once per pipeline; about 750 rows)."""
        if self._areas is None:
            with self.service.sessions() as db:
                self._areas = [
                    {
                        "name": a.name,
                        "aliases": list(a.aliases or []),
                        "kind": a.kind,
                        "latitude": a.latitude,
                        "longitude": a.longitude,
                        "radius_m": a.radius_m,
                    }
                    for a in db.scalars(select(Area))
                ]
        return self._areas

    def bounds(self, request: TripRequest) -> Bounds:
        """The user's base, areas to keep to and areas to avoid, resolved to geometry."""
        areas = self.area_rows()
        found = Bounds()
        for name in request.areas:
            zone = resolve(name, areas)
            found.keep.append(zone) if zone else found.unknown.append(name)
        for name in request.avoid_areas:
            zone = resolve(name, areas)
            found.avoid.append(zone) if zone else found.unknown.append(name)
        if request.base:
            zone = resolve(request.base, areas)
            if zone is None:
                found.unknown.append(request.base)
            else:
                found.base = zone
                if request.max_travel_minutes and zone.centre:
                    found.reach_m = reach_metres(request.max_travel_minutes)
        return found

    def types(self, place_ids: list[str]) -> dict[str, list[str]]:
        """Wikidata type labels of catalogue places."""
        if not place_ids:
            return {}
        with self.service.sessions() as db:
            rows = db.execute(
                select(EntityTag.place_id, EntityTag.label).where(
                    EntityTag.kind == "type",
                    EntityTag.place_id.in_([uuid.UUID(i) for i in place_ids]),
                )
            ).all()
        found: dict[str, list[str]] = {}
        for place_id, label in rows:
            found.setdefault(str(place_id), []).append(label)
        return found

    def not_stops(self, place_ids: list[str]) -> set[str]:
        """Places whose Wikidata type makes them no visit at all (exchanges, clubs)."""
        return {
            i
            for i, labels in self.types(place_ids).items()
            if any(NOT_A_STOP.search(label) for label in labels)
        }

    def clashing(self, candidates: list[dict[str, Any]], themes: list[str]) -> set[str]:
        """Candidates a disliked theme describes ("modern art": Tate Modern)."""
        wanted = [w for w in (theme_words(t) for t in themes) if w]
        if not wanted or not candidates:
            return set()
        types = self.types([c["id"] for c in candidates])
        return {
            c["id"]
            for c in candidates
            if any(describes(place_text(c, types.get(c["id"], [])), w) for w in wanted)
        }

    def relate(self, candidates: list[dict[str, Any]], interests: list[str]) -> None:
        """Candidates without an interest match gain one their description names.

        Fillers are ranked by interest match; live, a cemetery lover's days were filled
        with squares while Highgate Cemetery, typed "cemetery", sat unmatched in the pool.
        """
        wanted = [
            (interest, [w for w in mention_words(interest) if w not in GENERIC_WORDS])
            for interest in interests
            if not generic_interest(interest)
        ]
        wanted = [(interest, words) for interest, words in wanted if words]
        if not wanted or not candidates:
            return
        types = self.types([c["id"] for c in candidates])
        for candidate in candidates:
            text_ = place_text(candidate, types.get(candidate["id"], []))
            hits = [interest for interest, words in wanted if describes(text_, words)]
            if hits:
                candidate["supported_matches"] = hits[:2]
                if not candidate.get("matches"):
                    candidate["matches"] = hits[:2]

    def substitutes(
        self,
        request: TripRequest,
        london: uuid.UUID,
        bounds: Bounds,
        candidates: list[dict[str, Any]],
        excluded: set[str] | frozenset[str],
    ) -> list[str]:
        """Find grounded alternatives with a thematic match and local preference."""
        pool = [c for c in candidates if c["id"] not in excluded and bounds.allows_entry(c)]
        centre = bounds.base.centre if bounds.base else None
        categories = frozenset(interest_categories(request.interests))
        if centre and categories:
            pool += self.spares(
                london,
                [centre],
                set(excluded) | {c["id"] for c in pool},
                list(request.avoid_categories),
                per_centre=5,
                categories=categories,
                radius=4000,
                within=bounds,
            )
        types = self.types([c["id"] for c in pool])
        skipped = self.clashing(pool, request.avoid_themes)
        themes = [
            [w for w in mention_words(interest) if w not in GENERIC_WORDS and w != "local"]
            for interest in request.interests
            if not generic_interest(interest)
        ]
        ranked: list[tuple[int, float, str]] = []
        for c in pool:
            labels = types.get(c["id"], [])
            if c["id"] in skipped or any(NOT_A_FILLER.search(label) for label in labels):
                continue
            if c["category"] in request.avoid_categories:
                continue
            distance = 0.0
            if centre:
                if c["latitude"] is None or c["longitude"] is None:
                    continue
                distance = _metres(centre, (c["latitude"], c["longitude"]))
                if distance > 6000:
                    continue
            score = sum(describes(place_text(c, labels), words) for words in themes)
            if score or (centre and c["category"] in categories and distance <= 2500):
                ranked.append((-score, distance, c["name"]))
        return list(dict.fromkeys(name for _, _, name in sorted(ranked)))[:2]

    def famous(
        self,
        london: uuid.UUID,
        limit: int,
        category: str | None = None,
        mention: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Best-known places that pass the normal search eligibility, by popularity.

        `category` limits the catalogue category; `mention` requires every word in the
        place's published source text.
        """
        sql, params = eligible_sql(
            PlaceSearch(
                query=category or "places",
                destination_id=london,
                categories=[category] if category else [],
            )
        )
        where = ""
        for n, word in enumerate(mention or []):
            if not re.fullmatch(r"[a-z]{3,}", word):
                raise ValueError("Mention words are lower-case letters only")
            where += (" AND " if where else " WHERE ") + f"e.text ILIKE :mention{n}"
            params[f"mention{n}"] = f"%{word}%"
        with self.service.sessions() as db:
            rows = db.execute(
                text(
                    sql + "SELECT DISTINCT e.entity_id, e.name, e.category, e.latitude, "
                    "e.longitude, p.popularity FROM eligible e "
                    "JOIN places p ON p.id = e.entity_id" + where
                ),
                params,
            ).mappings()
            ranked = sorted((dict(r) for r in rows), key=lambda r: -int(r["popularity"] or 0))
        return ranked[:limit]

    @staticmethod
    def resolve(row: dict[str, Any], run: Any) -> Any:
        """The same place found by name, so it carries its cited evidence."""
        key = str(row["entity_id"])
        return next(
            (h for h in run(str(row["name"]), 3, [row["category"]]) if str(h.id) == key), None
        )

    def spares(
        self,
        london: uuid.UUID,
        centres: list[tuple[float, float]],
        known: set[str],
        avoid: list[str],
        per_centre: int = 3,
        categories: frozenset[str] | None = None,
        radius: float = FILL_RADIUS_M,
        within: Bounds | None = None,
    ) -> list[dict[str, Any]]:
        """Well-known eligible places near each day's centre, as extra candidates.

        The interest search can leave nothing worth adding near a day (live: a family
        day held only the Tower of London). Spares are offered "if time allows".
        """
        rows = [
            r
            # The whole eligible catalogue (about 1,100 places): a cut at the best-known
            # 800 left outer districts without spares (Wimbledon's Cannizaro Park).
            for r in self.famous(london, SPARE_SCAN)
            if str(r["entity_id"]) not in known
            and r["category"] not in avoid
            and r["category"] not in FILL_SKIP
            and (categories is None or r["category"] in categories)
            and (within is None or within.allows(float(r["latitude"]), float(r["longitude"])))
        ]
        listed = set(self.guide_notes([str(r["entity_id"]) for r in rows]))
        weak = self.unvisitable([str(r["entity_id"]) for r in rows])
        rows = [r for r in rows if str(r["entity_id"]) not in weak]
        rows = sorted(
            (
                r
                for r in rows
                # Spares are guide listings when the guide is loaded; fame otherwise.
                if (str(r["entity_id"]) in listed)
                or (not listed and int(r["popularity"] or 0) >= FILL_MIN_POPULARITY)
            ),
            key=lambda r: (
                -(int(r["popularity"] or 0) + GUIDE_BONUS * (str(r["entity_id"]) in listed))
            ),
        )
        search = self.service.tools.search

        def run(query: str, limit: int, categories: list[str]) -> list[Any]:
            try:
                request = PlaceSearch(
                    query=query, destination_id=london, limit=limit, categories=categories
                )
                return list(search.search(request).results)
            except (ValueError, ValidationError, OperationalError):
                # A search past its 1.5 s bound is skipped, not fatal (live: a cold
                # start timed out one search and failed a whole three-day plan).
                return []

        chosen: list[dict[str, Any]] = []
        for centre in centres:
            near = [
                r
                for r in rows
                if _metres(centre, (float(r["latitude"]), float(r["longitude"]))) <= radius
            ][:per_centre]
            for row in near:
                if any(c["id"] == str(row["entity_id"]) for c in chosen):
                    continue
                hit = self.resolve(row, run)
                if hit is not None:
                    key = str(row["entity_id"])
                    chosen.append(
                        {**entry(hit), "popularity": row["popularity"], "guide": key in listed}
                    )
        return chosen

    def unvisitable(self, place_ids: list[str]) -> set[str]:
        """Places whose Wikidata type makes them no filler (offices, stations, LSE)."""
        return {
            i
            for i, labels in self.types(place_ids).items()
            if any(NOT_A_FILLER.search(label) for label in labels)
        }

    def guide_notes(self, place_ids: list[str]) -> dict[str, str]:
        """Places listed in the Wikivoyage London guide, with the listing's kind."""
        if not place_ids:
            return {}
        with self.service.sessions() as db:
            rows = db.execute(
                select(SourceRecord.place_id, GuideListing.kind)
                .join(GuideListing, GuideListing.qid == SourceRecord.external_id)
                .where(
                    SourceRecord.provider == "wikidata",
                    SourceRecord.place_id.in_([uuid.UUID(i) for i in place_ids]),
                )
            ).all()
        notes: dict[str, str] = {}
        for place_id, kind in rows:
            notes.setdefault(str(place_id), kind)
        return notes

    def experiences(self, snapshot: dict[str, Any], request: TripRequest) -> list[dict[str, Any]]:
        """Things to do near each day's stops, from the travel guide's "do" listings.

        Optional ideas, not scheduled visits: shows, walks, tours, river trips. Ranked by
        the user's interest words, then evening fit and distance; sports centres, golf,
        casinos and nightclubs are left out. Guide text is shown with its attribution
        and marked unchecked (hours and prices in the guide can be out of date).
        """
        where = {
            str(c["id"]): (float(c["latitude"]), float(c["longitude"]))
            for c in snapshot.get("candidates", [])
            if c.get("latitude") is not None and c.get("longitude") is not None
        }
        planned = {
            str(i.get("place_id")) for d in snapshot.get("days", []) for i in d.get("items", [])
        }
        with self.service.sessions() as db:
            rows = db.execute(
                select(
                    GuideListing.name,
                    GuideListing.description,
                    GuideListing.url,
                    GuideListing.page,
                    GuideListing.hours,
                    GuideListing.price,
                    GuideListing.latitude,
                    GuideListing.longitude,
                    SourceRecord.place_id,
                )
                .outerjoin(
                    SourceRecord,
                    (SourceRecord.external_id == GuideListing.qid)
                    & (SourceRecord.provider == "wikidata"),
                )
                .where(GuideListing.kind == "do", GuideListing.latitude.is_not(None))
            ).all()
        words = {
            w
            for i in request.interests
            if not generic_interest(i)
            for w in mention_words(i)
            if w not in GENERIC_WORDS
        }
        evening = runs_into_evening(request)
        suggestions: list[dict[str, Any]] = []
        used: set[str] = set()
        for day in snapshot.get("days", []):
            when = date.fromisoformat(day["date"])
            stops = [
                (str(i.get("name")), where[str(i.get("place_id"))])
                for i in day.get("items", [])
                if i.get("kind") == "visit" and str(i.get("place_id")) in where
            ]
            if not stops:
                continue
            ranked = []
            for row in rows:
                text = f"{row.name} {row.description or ''}".casefold()
                if (
                    row.name.casefold() in used
                    or EXPERIENCE_SKIP.search(text)
                    or not idea_fits(text + " " + (row.hours or ""), when, request)
                ):
                    continue
                if row.place_id is not None and str(row.place_id) in planned:
                    continue  # already a visit in this plan
                near, metres = min(
                    (
                        (name, _metres(point, (row.latitude, row.longitude)))
                        for name, point in stops
                    ),
                    key=lambda pair: pair[1],
                )
                if metres > EXPERIENCE_RADIUS_M:
                    continue
                matched = sum(bool(re.search(rf"\b{re.escape(w)}", text)) for w in words)
                if words and not matched:
                    continue
                score = 2 * matched
                score += bool(EXPERIENCE_GOOD.search(text))
                score += evening and bool(EXPERIENCE_EVENING.search(text))
                ranked.append((-score, metres, row, near))
            theatre = False
            chosen = 0
            for _, metres, row, near in sorted(ranked, key=lambda r: (r[0], r[1])):
                if chosen == 2:
                    break
                is_theatre = bool(THEATRE.search(row.name))
                if row.name.casefold() in used or (is_theatre and theatre):
                    continue  # one show idea a day; a listing on two pages counts once
                theatre = theatre or is_theatre
                chosen += 1
                used.add(row.name.casefold())
                suggestions.append(
                    {
                        "date": day.get("date"),
                        "name": row.name,
                        "about": short_text(row.description or "", 240) or None,
                        "near": near,
                        "distance_m": int(metres),
                        "hours": row.hours,
                        "price": row.price,
                        "url": row.url,
                        "source": "https://en.wikivoyage.org/wiki/" + row.page.replace(" ", "_"),
                        "attribution": "Wikivoyage contributors, CC BY-SA 4.0",
                        "kind": "event_listing"
                        if EXPERIENCE_EVENING.search(f"{row.name} {row.description or ''}")
                        else "activity_listing",
                    }
                )
        return suggestions

    # ---- 3. propose and ground -------------------------------------------------------
    def propose(
        self,
        guard: Guard,
        request: TripRequest,
        candidates: list[dict[str, Any]],
        must_see: dict[str, str | None],
        london: uuid.UUID,
        state: Mapping[str, Any],
        exclude: frozenset[str] = frozenset(),
        within: Bounds | None = None,
    ) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
        """The model names places; only names grounded in the catalogue are planned.

        See the README's architecture section. Returns picks, the proposed names that could
        not be verified (reported, never planned) and token usage. `candidates` gains the
        grounded entries so the planner and narration can use them.
        """
        days = request.days or 1
        count = min(20, day_stops(request) * days)
        extra = PROPOSE_EXTRA_PER_DAY * days
        generic = {t for t in request.interests if generic_interest(t)}
        finds = [
            {"name": c["name"], "category": c["category"], "matches": c["matches"][:2]}
            for c in candidates
            if any(m not in generic for m in c.get("matches", []))
        ][:15]
        start = request.date_from
        dates = (
            f"{start:%d %b %Y} to {start + timedelta(days=days - 1):%d %b %Y}"
            if start
            else "dates not given"
        )
        answer, usage = self.call(
            guard,
            state,
            PROPOSE.format(count=count, days=days, dates=dates, extra=extra),
            {
                "request": request.model_dump(mode="json", exclude={"intent"}),
                "catalogue_finds": finds,
            },
            PROPOSE_SCHEMA,
            # Up to 20 stops and 15 alternates with short reasons.
            2200,
        )
        avoid = [c for c in request.avoid_categories if c in CATALOGUE]
        grouped_names: dict[str, list[dict[str, Any]]] = {}
        for candidate in candidates:
            grouped_names.setdefault(name_key(candidate["name"]), []).append(candidate)
        known = {key: rows[0] for key, rows in grouped_names.items() if len(rows) == 1}
        picks: list[dict[str, Any]] = []
        unverified: list[str] = []
        rows = answer.get("stops", []) if isinstance(answer.get("stops"), list) else []
        for row in rows[: count + extra]:
            if not isinstance(row, dict):
                continue
            name = " ".join(str(row.get("name", "")).split())[:80]
            if not name:
                continue
            key = name_key(name)
            found = (
                None
                if len(grouped_names.get(key, [])) > 1
                else (known.get(key) or self.ground(name, london, avoid))
            )
            if found is None:
                if name not in unverified:
                    unverified.append(name)
                continue
            if (
                found["category"] in avoid
                or found["id"] in exclude
                or found["id"] in {p["id"] for p in picks}
                or (within is not None and not within.allows_entry(found))
            ):
                continue
            if found["id"] not in {c["id"] for c in candidates}:
                candidates.append(found)
            known.setdefault(name_key(found["name"]), found)
            minutes = row.get("minutes")
            picks.append(
                {
                    "id": found["id"],
                    "name": found["name"],
                    "reason": " ".join(str(row.get("reason", "")).split())[:200],
                    "minutes": minutes if type(minutes) is int and 5 <= minutes <= 480 else None,
                }
            )
        if len(picks) < MIN_GROUNDED:
            # Too little verified: complete from the retrieved catalogue pool, in order.
            for c in candidates:
                if len(picks) >= count:
                    break
                if (
                    c["id"] not in {p["id"] for p in picks}
                    and c["id"] not in exclude
                    and c["category"] not in avoid
                    and (within is None or within.allows_entry(c))
                ):
                    picks.append(
                        {
                            "id": c["id"],
                            "name": c["name"],
                            "reason": "Matches your request in the verified catalogue.",
                            "minutes": None,
                        }
                    )
        for name, place_id in must_see.items():
            if place_id and place_id not in {p["id"] for p in picks}:
                chosen = next(c for c in candidates if c["id"] == place_id)
                picks.insert(
                    0, {"id": place_id, "name": chosen["name"], "reason": f"You asked for {name}."}
                )
        images = {c["id"]: c.get("image") for c in candidates}
        for pick in picks:
            pick["image"] = images.get(pick["id"])  # Attributed Commons thumbnail or None.
        if not picks:
            raise ProviderFault("INVALID_MODEL_ACTION")
        return picks[:MAX_PICKS], unverified[:10], usage

    def ground(self, name: str, london: uuid.UUID, avoid: list[str]) -> dict[str, Any] | None:
        """A proposed name as a catalogue entry, or None when it cannot be verified.

        Catalogue name search first (eligibility filters apply); then a Wikivoyage
        listing with that name, through its Wikidata ID. Names must match closely: a
        proposed "Westminster" does not become "Westminster Abbey".
        """
        search = self.service.tools.search

        def run(query: str) -> list[Any]:
            try:
                return list(
                    search.search(
                        PlaceSearch(
                            query=query,
                            destination_id=london,
                            limit=6,
                            exclude_categories=avoid,
                        )
                    ).results
                )
            except (ValueError, ValidationError, OperationalError):
                return []

        hits = run(name)
        hit = best_name_match(name, hits) or self.alias_match(name, hits)
        if hit is None:
            with self.service.sessions() as db:
                listings = db.execute(
                    select(Place.id, Place.name)
                    .join(SourceRecord, SourceRecord.place_id == Place.id)
                    .join(GuideListing, GuideListing.qid == SourceRecord.external_id)
                    .where(
                        SourceRecord.provider == "wikidata",
                        Place.status == "active",
                        func.lower(GuideListing.name) == name.casefold(),
                    )
                    .distinct()
                    .limit(2)
                ).all()
            if len(listings) == 1:
                identifier, listed = listings[0]
                hit = next((h for h in run(listed) if h.id == identifier), None)
        if hit is None:
            return None
        found = entry(hit)
        with self.service.sessions() as db:
            row = db.execute(
                select(Place.popularity, Place.image).where(Place.id == hit.id)
            ).first()
        if row:
            found["popularity"], found["image"] = row
        found["guide"] = bool(self.guide_notes([str(hit.id)]))
        return found

    def alias_match(self, name: str, hits: list[Any]) -> Any | None:
        """A hit whose Wikidata alias is the proposed name.

        Live: "Houses of Parliament" (Palace of Westminster) and "Cabinet War Rooms"
        (Churchill War Rooms) were reported unverified although catalogued.
        """
        if not hits:
            return None
        key = name_key(name)
        with self.service.sessions() as db:
            rows = db.execute(
                select(SourceRecord.place_id, SourceAssertion.value)
                .join(SourceAssertion, SourceAssertion.source_id == SourceRecord.id)
                .where(
                    SourceRecord.provider == "wikidata",
                    SourceRecord.place_id.in_([h.id for h in hits]),
                    SourceAssertion.key == "aliases",
                    SourceAssertion.revision == SourceRecord.revision,
                )
            ).all()
        matched = {
            place_id
            for place_id, aliases in rows
            if isinstance(aliases, list) and any(name_key(str(a)) == key for a in aliases)
        }
        return next((h for h in hits if h.id in matched), None) if len(matched) == 1 else None

    # ---- 3b. select (no longer used by the live pipeline) ---------------------------
    def select(
        self,
        guard: Guard,
        request: TripRequest,
        candidates: list[dict[str, Any]],
        must_see: dict[str, str | None],
        state: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        days = request.days or 1
        count = min(20, day_stops(request) * days)
        listed = [
            {
                "n": n,
                "name": c["name"],
                "category": c["category"],
                "popularity": c.get("popularity", 0),
                "about": c["about"][:220],
                "matches": c.get("matches", [])[:3],
                "travel_guide": bool(c.get("guide")),
                "must_see": c["id"] in must_see.values(),
            }
            for n, c in enumerate(candidates, 1)
        ]
        answer, usage = self.call(
            guard,
            state,
            SELECT.format(count=count, days=days),
            {
                "request": request.model_dump(mode="json", exclude={"intent"}),
                "candidates": listed,
            },
            SELECT_SCHEMA,
            900,
        )
        picks: list[dict[str, Any]] = []
        for row in answer.get("stops", []) if isinstance(answer.get("stops"), list) else []:
            n = row.get("n") if isinstance(row, dict) else None
            if type(n) is not int or not 1 <= n <= len(candidates):
                continue  # Only listed candidates; anything else is discarded.
            chosen = candidates[n - 1]
            if chosen["id"] in {p["id"] for p in picks}:
                continue
            reason = " ".join(str(row.get("reason", "")).split())[:200]
            minutes = row.get("minutes")
            picks.append(
                {
                    "id": chosen["id"],
                    "name": chosen["name"],
                    "reason": reason,
                    "minutes": minutes if type(minutes) is int and 5 <= minutes <= 480 else None,
                }
            )
        for name, place_id in must_see.items():
            if place_id and place_id not in {p["id"] for p in picks}:
                chosen = next(c for c in candidates if c["id"] == place_id)
                picks.insert(
                    0, {"id": place_id, "name": chosen["name"], "reason": f"You asked for {name}."}
                )
        images = {c["id"]: c.get("image") for c in candidates}
        for pick in picks:
            pick["image"] = images.get(pick["id"])  # Attributed Commons thumbnail or None.
        if not picks:
            raise ProviderFault("INVALID_MODEL_ACTION")
        return picks[:20], usage

    # ---- planner constraints and the needs the server can state honestly -------------
    def constraints(
        self,
        request: TripRequest,
        london: uuid.UUID,
        consent: bool,
        must_see: dict[str, str | None],
        visited: dict[str, str | None] | None = None,
        avoided: dict[str, str | None] | None = None,
        bounds: Bounds | None = None,
    ) -> tuple[dict[str, Any], list[Need]]:
        today = datetime.now(ZoneInfo("Europe/London")).date()
        needs: list[Need] = []
        start = request.date_from
        if start is None or start < today:
            start = today + timedelta(days=1)
            needs.append(
                Need(
                    need="Trip dates",
                    status="not_applied",
                    detail=f"No usable date was given, so the plan starts on {start.isoformat()}.",
                )
            )
        days = request.days or 1
        if request.days is None:
            needs.append(Need(need="Trip length", status="not_applied", detail="Assumed one day."))
        careful = request.accessibility != "none" or request.walking in {"low", "very_low"}
        very = request.accessibility == "wheelchair" or request.walking == "very_low"
        day_start, day_end, hours_need = daily_hours(request)
        if hours_need:
            needs.append(hours_need)
        constraints: dict[str, Any] = {
            "destination_id": str(london),
            "date_from": start.isoformat(),
            "days": days,
            "daily_window": {"start": f"{day_start:%H:%M}", "end": f"{day_end:%H:%M}"},
            # Lunch may start 12:00-13:45. Live, a real TfL leg five minutes longer than its
            # estimate pushed lunch one minute past a 12:30-14:00 window: the museum moved
            # after lunch and the morning kept a two-hour gap.
            "meal_window": {"start": "12:00", "end": "14:30"},
            # Dinner joins days that run past about 19:15; most indoor venues close earlier.
            "dinner_window": {"start": "18:30", "end": "20:30"},
            "indoor_until": f"{INDOOR_UNTIL:%H:%M}",
            "indoor_from": f"{INDOOR_FROM:%H:%M}",
            # London stops are often 2+ km apart: public transport, and TfL returns
            # walk-only journeys for short hops. Live, keen walkers were planned on foot
            # with a 2 km leg cap, which left whole areas unreachable and days ending
            # at 16:00; they now get a larger daily walking allowance instead.
            "mode": "walk" if request.travel_mode == "walk" else "transit",
            "allow_estimated_walking": consent and not request.reject_travel_estimates,
            "pace": "slow" if request.with_children else request.pace,
            "excluded_categories": list(request.avoid_categories),
            "must_see_ids": [i for i in must_see.values() if i],
            "excluded_place_ids": [
                i for i in [*(visited or {}).values(), *(avoided or {}).values()] if i
            ],
            "accessibility_required": request.accessibility != "none",
            "budget_pence": request.budget_pence,
            "require_verified_budget": request.budget_pence is not None,
            "max_walk_m_day": 1500
            if very
            else 3000
            if careful
            else 12000
            if request.walking == "keen"
            else 8000,
            "max_walk_m_leg": 400 if very else 800 if careful else 2000,
        }
        if request.max_walk_m_day is not None:
            constraints["max_walk_m_day"] = request.max_walk_m_day
        if request.max_walk_m_leg is not None:
            constraints["max_walk_m_leg"] = request.max_walk_m_leg
        if request.max_walk_m_day is not None or request.max_walk_m_leg is not None:
            constraints["require_verified_walking"] = True
        if not constraints["allow_estimated_walking"]:
            needs.append(
                Need(
                    need="Travel between stops",
                    status="not_applied",
                    detail="Only provider-reported connections can be scheduled. A stop may be "
                    "left out if its connections cannot be checked.",
                )
            )
        if careful:
            needs.append(
                Need(
                    need="Limited walking" if request.accessibility == "none" else "Accessibility",
                    status="partly",
                    detail="Transit requests ask TfL for step-free access to the vehicle "
                    "where accessibility is needed. Access at venues and along the complete "
                    "journey still needs checking.",
                )
            )
        moved, timing = arrival_departure(request, start, days, day_start, day_end)
        constraints.update(moved)
        start = date.fromisoformat(constraints["date_from"])
        days = constraints["days"]
        constraints["closed_dates"] = [d.isoformat() for d in holiday_closures(start, days)]
        if bounds and bounds.base and bounds.base.centre:
            anchor = route_point(bounds.base.centre)
            constraints.update(
                start=anchor, end=anchor, max_base_travel_minutes=request.max_travel_minutes
            )
        if (
            request.airport_arrival_at
            and request.arrival_heathrow_terminal
            and start == (request.date_from or start)
        ):
            constraints["first_day_origin"] = route_point(
                HEATHROW_STATIONS[request.arrival_heathrow_terminal]
            )
        if (
            request.airport_return_by
            and request.return_heathrow_terminal
            and days == (request.days or 1)
        ):
            constraints["last_day_destination"] = route_point(
                HEATHROW_STATIONS[request.return_heathrow_terminal]
            )
            if timing and timing.status == "applied":
                # The planner now budgets an actual station connection within this deadline.
                # Keep the original early cutoff when it was earlier for another explicit reason.
                constraints["last_day_end"] = request.airport_return_by.strftime("%H:%M")
                timing = timing.model_copy(
                    update={
                        "detail": "The final connection must reach the Heathrow station by "
                        + request.airport_return_by.strftime("%H:%M")
                        + ". Allow additional time if you need to reach check-in or a gate."
                    }
                )
        if timing:
            needs.append(timing)
        for diet in request.diet:
            needs.append(
                Need(
                    need=diet.replace("_", "-") + " food",
                    status="partly",
                    detail="Each meal break links to a map search for "
                    + diet.replace("_", "-")
                    + " restaurants near that stop. The app does not check restaurants; "
                    "confirm with the restaurant.",
                )
            )
        if any(re.search(r"\bshop", i.casefold()) for i in request.interests):
            # Live: "shopping" was kept as an interest but no stop or need mentioned it.
            needs.append(
                Need(
                    need="Shopping",
                    status="partly",
                    detail="Shopping streets (e.g. Oxford Street, Carnaby Street) and "
                    "historic markets are offered where they fit a day; single shops and "
                    "department stores are not in the catalogue.",
                )
            )
        if request.cuisines:
            names = " and ".join(c.replace("_", " ") for c in request.cuisines)
            needs.append(
                Need(
                    need=names[:1].upper() + names[1:] + " food",
                    status="partly",
                    detail="Each meal break links to a map search for "
                    + (
                        "these cuisines, one per meal in turn,"
                        if len(request.cuisines) > 1
                        else "this cuisine"
                    )
                    + " near that stop. The app does not check restaurants.",
                )
            )
        if request.budget == "low":
            needs.append(
                Need(
                    need="Low budget",
                    status="partly",
                    detail="Admission prices are unknown in the catalogue; check official "
                    "sites. Many parks, squares and churches are free to enter.",
                )
            )
        for name, place_id in must_see.items():
            if not place_id:
                needs.append(
                    Need(
                        need=f"Must see: {name}",
                        status="not_applied",
                        detail="Not found in the London catalogue.",
                    )
                )
        if visited:
            seen = [n for n, i in visited.items() if i]
            missing = [n for n, i in visited.items() if not i]
            if seen:
                needs.append(
                    Need(
                        need="Places you have already seen",
                        status="applied",
                        detail="Not planned again: " + ", ".join(seen)[:250] + ".",
                    )
                )
            if missing:
                needs.append(
                    Need(
                        need="Other places you have seen",
                        status="partly",
                        detail="Not found in the catalogue, so not excluded by name: "
                        + ", ".join(missing)[:220]
                        + ".",
                    )
                )
        if avoided:
            skipped = [n for n, i in avoided.items() if i]
            unknown = [n for n, i in avoided.items() if not i]
            if skipped:
                needs.append(
                    Need(
                        need="Places you asked to skip",
                        status="applied",
                        detail="Not planned: " + ", ".join(skipped)[:250] + ".",
                    )
                )
            if unknown:
                needs.append(
                    Need(
                        need="Other places to skip",
                        status="partly",
                        detail="Not found in the catalogue, so not excluded by name: "
                        + ", ".join(unknown)[:220]
                        + ".",
                    )
                )
        if request.avoid_themes:
            needs.append(
                Need(
                    need="Things you dislike: " + ", ".join(request.avoid_themes)[:120],
                    status="partly",
                    detail="Places whose catalogue description matches are left out; "
                    "others are judged from their descriptions and may still slip through.",
                )
            )
        needs += self.bound_needs(request, bounds)
        if any((d.month, d.day) == (12, 25) for d in (start + timedelta(n) for n in range(days))):
            needs.append(
                Need(
                    need="Christmas Day",
                    status="partly",
                    detail="London's buses, Tube and trains do not run on 25 December and "
                    "most sights are closed. The itinerary cannot use ordinary transit "
                    "between stops that day.",
                )
            )
        for place in request.unsupported_places:
            needs.append(
                Need(
                    need=place,
                    status="not_applied",
                    detail="Only London is supported; this part of the trip is not planned.",
                )
            )
        for other in request.other_needs:
            needs.append(
                Need(
                    need=other,
                    status="not_verifiable",
                    detail="The app has no data to check this.",
                )
            )
        return constraints, needs

    @staticmethod
    def planning_block(
        request: TripRequest, constraints: dict[str, Any], needs: list[Need]
    ) -> tuple[str, str] | None:
        for need in needs:
            if need.need == "Arrival and departure times" and need.status == "not_applied":
                return "infeasible", need.detail
        if request.date_from and request.date_from < datetime.now(ZoneInfo("Europe/London")).date():
            return "needs_clarification", "The requested trip date has passed. Choose a new date."
        if (
            request.day_start
            and request.day_end
            and _span(request.day_start, request.day_end) < MIN_DAY
        ):
            return "needs_clarification", "Choose a sightseeing window of at least two hours."
        if request.travel_mode == "transit" and any(
            value.endswith("-12-25") for value in constraints["closed_dates"]
        ):
            return (
                "infeasible",
                "Ordinary London public transport does not run on Christmas Day. "
                "Change the travel mode or date.",
            )
        if request.travel_mode == "unsupported":
            return "needs_clarification", "Choose walking or public transport for this itinerary."
        if request.max_travel_minutes is not None and not request.base:
            return "needs_clarification", "Where should the maximum journey time be measured from?"
        return None

    @staticmethod
    def bound_needs(request: TripRequest, bounds: Bounds | None) -> list[Need]:
        """What the planner did with the user's base and areas, stated honestly."""
        if bounds is None:
            return []
        needs: list[Need] = []
        if bounds.base and bounds.reach_m:
            needs.append(
                Need(
                    need=f"Within {request.max_travel_minutes} minutes of {request.base}",
                    status="partly",
                    detail=f"Stops are kept within about {bounds.reach_m / 1000:.0f} km of "
                    f"{bounds.base.label}, based on approximate travel reach. The first and "
                    "last connections use the area centre; check their route evidence.",
                )
            )
        elif bounds.base:
            needs.append(
                Need(
                    need=f"Staying in {request.base}",
                    status="partly",
                    detail="The first and last connections use the approximate centre of this area "
                    "when its location is available.",
                )
            )
        if bounds.keep:
            needs.append(
                Need(
                    need="Areas to keep to",
                    status="applied",
                    detail="Stops are kept within "
                    + ", ".join(z.label for z in bounds.keep)[:200]
                    + " (approximate catalogue area boundaries).",
                )
            )
        if bounds.avoid:
            needs.append(
                Need(
                    need="Areas to avoid",
                    status="applied",
                    detail="No stops in " + ", ".join(z.label for z in bounds.avoid)[:200] + ".",
                )
            )
        if bounds.unknown:
            needs.append(
                Need(
                    need="Areas not recognised",
                    status="not_applied",
                    detail="Not found among London's districts and boroughs: "
                    + ", ".join(bounds.unknown)[:200]
                    + ".",
                )
            )
        return needs

    # ---- 5. narrate -----------------------------------------------------------------
    def narrate(
        self,
        guard: Guard,
        request: TripRequest,
        snapshot: dict[str, Any],
        picks: list[dict[str, Any]],
        candidates: list[dict[str, Any]],
        needs: list[Need],
        state: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]:
        about = {c["id"]: c for c in candidates}
        reasons = {p["id"]: p["reason"] for p in picks}
        stops: list[dict[str, Any]] = []
        excerpts: dict[int, list[int]] = {}
        sources: list[dict[str, Any]] = []
        for day in snapshot.get("days", []):
            for item in day.get("items", []):
                if item.get("kind") != "visit":
                    continue
                pid = str(item.get("place_id"))
                n = len(stops) + 1
                text = about.get(pid, {}).get("about", "")
                ids = []
                if text:
                    sources.append({"s": len(sources) + 1, "text": text})
                    ids.append(len(sources))
                excerpts[n] = ids
                stops.append(
                    {
                        "n": n,
                        "place_id": pid,
                        "name": item.get("name"),
                        "date": day.get("date"),
                        "start": str(item.get("start", ""))[11:16],
                        "selected_because": reasons.get(pid, ""),
                        "excerpts": ids,
                    }
                )
        answer, usage = self.call(
            guard,
            state,
            NARRATE + f" Write overview, why, photo_tip and notes in the language with ISO 639-1 "
            f"code '{request.language}'.",
            {
                "user": {
                    "interests": request.interests,
                    "diet": request.diet,
                    "accessibility": request.accessibility,
                    "walking": request.walking,
                },
                "stops": [{k: v for k, v in s.items() if k != "place_id"} for s in stops],
                "excerpts": sources,
                "needs": [
                    {"i": i, "need": n.need, "status": n.status, "detail": n.detail}
                    for i, n in enumerate(needs, 1)
                ],
            },
            NARRATE_SCHEMA,
            # Room for every stop and need; a cut-off answer would be rejected whole.
            min(2800, 700 + 160 * len(stops) + 60 * len(needs)),
        )
        by_n = {s["n"]: s for s in stops}
        written: list[dict[str, Any]] = []
        for row in answer.get("stops", []) if isinstance(answer.get("stops"), list) else []:
            num = row.get("n") if isinstance(row, dict) else None
            if type(num) is not int or num not in by_n or num in {w["n"] for w in written}:
                continue
            n = num
            cited = [
                s for s in row.get("sources", []) if type(s) is int and s in excerpts.get(n, [])
            ]
            tip = cultural_prose(row.get("photo_tip"), 200)
            written.append(
                {
                    "n": n,
                    "place_id": by_n[n]["place_id"],
                    "name": by_n[n]["name"],
                    "why": cultural_prose(row.get("why"), 320) if cited else "",
                    # A tip needs a cited excerpt; otherwise it would be unsupported.
                    "photo_tip": tip if tip and cited else None,
                    "sources": cited,
                }
            )
        notes = {
            row["i"]: " ".join(str(row.get("note", "")).split())[:300]
            for row in answer.get("needs", [])
            if isinstance(row, dict) and type(row.get("i")) is int
        }
        checked = [
            n.model_copy(update={"note": notes.get(i)}).model_dump() for i, n in enumerate(needs, 1)
        ]
        return {
            "overview": cultural_prose(answer.get("overview"), 700),
            "stops": written,
            "needs": checked,
            "sources": [{"s": s["s"], "text": s["text"][:200]} for s in sources],
        }, usage
