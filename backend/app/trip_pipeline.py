"""Understand → retrieve → select → (verify & schedule) → narrate for live trip requests.

Three model calls with strict JSON shapes. Everything between them is deterministic:
catalogue retrieval through the normal eligibility filters, planning, real legs and
meal breaks. Model output never becomes a place, time, price or permission by itself.
"""

import re
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, text

from app.models import Destination, Place
from app.provider_http import Guard, ProviderFault
from app.refinement import FILL_MIN_POPULARITY, FILL_RADIUS_M, FILL_SKIP, _metres
from app.search import eligible_sql
from app.search_contracts import PlaceSearch
from app.trip_contracts import (
    CATALOGUE,
    NARRATE_SCHEMA,
    SELECT_SCHEMA,
    UNDERSTAND_SCHEMA,
    Need,
    TripRequest,
)

# Picks per day offered to the planner; it keeps what fits (at most six visits a day).
PACE_STOPS = {"slow": 4, "normal": 5, "fast": 6}
CATEGORY_WORDS = {
    "tourist_attraction": "tourist attraction",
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
    "shop": ("market",),  # shops are not catalogued; historic markets are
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
    }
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


def backstop(request: TripRequest, texts: list[str]) -> TripRequest:
    """Server checks on the model's reading of safety-relevant needs.

    Live, "our son uses a wheelchair" came back as accessibility "none" with the whole
    message copied into other_needs, so step-free legs and walking limits were
    skipped. A wheelchair mentioned anywhere always sets accessibility; children
    mentioned set with_children; an "other need" that repeats a whole message is dropped.
    """
    said = " ".join(texts)
    changes: dict[str, Any] = {}
    if request.accessibility == "none" and WHEELCHAIR.search(said):
        changes["accessibility"] = "wheelchair"
    if not request.with_children and CHILDREN.search(said):
        changes["with_children"] = True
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
            if word in text:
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
    if not (first or last):
        return {}, None
    changes: dict[str, Any] = {}
    done: list[str] = []
    skipped: list[str] = []
    if first:
        evening = max(day_end, _later(first, ARRIVAL_EVENING, LATEST_EVENING))
        if _span(first, evening) < MIN_VISIT:
            if days > 1:
                first_date, days = first_date + timedelta(days=1), days - 1
                done.append(f"arrival at {first:%H:%M} leaves the first day free")
            else:
                skipped.append(f"arrival at {first:%H:%M} leaves no time to visit")
        elif first > day_start:
            changes["first_day_start"] = f"{first:%H:%M}"
            if _span(first, day_end) < MIN_DAY:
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
                skipped.append(f"departure at {last:%H:%M} leaves no time to visit")
        elif last < day_end:
            changes["last_day_end"] = f"{last:%H:%M}"
            done.append(f"last day until {last:%H:%M}")
        else:
            done.append(f"last day until {day_end:%H:%M}")
    if skipped:
        changes.pop("first_day_start", None)
        changes.pop("first_day_end", None)
        changes.pop("last_day_end", None)
    changes["date_from"] = first_date.isoformat()
    changes["days"] = days
    detail = ("Planned " + "; ".join(done) + "." if done and not skipped else "") + (
        " Not applied: " + "; ".join(skipped) + "." if skipped else ""
    )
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


def day_stops(request: TripRequest) -> int:
    """Visits to aim for each day: the pace's count, more for long days (at most six).

    Live: a 09:00-21:30 day kept five stops and left 16:47-18:30 and the evening empty.
    """
    base = PACE_STOPS["slow" if request.with_children else request.pace]
    start, end, _ = daily_hours(request)
    hours = (end.hour * 60 + end.minute - start.hour * 60 - start.minute) / 60
    return min(6, max(base, round(base * hours / 10)))


def runs_into_evening(request: TripRequest) -> bool:
    return daily_hours(request)[1] > INDOOR_UNTIL


UNDERSTAND = """Extract a London trip request from the user's messages as JSON.
Use only what the user said; never invent preferences. Today is {today}.
intent: plan for trips, itineraries or recommendations of places/food; question for factual
questions; out_of_scope when nothing concerns London. Put non-London destinations in
unsupported_places. Resolve relative dates against today; null when no date is given.
days: sightseeing days (arrive Dec 10, leave Dec 12 -> 3). first_day_start/last_day_end:
earliest/latest sightseeing time implied by arrival/departure (about 2 h after landing at a
London airport, 3 h before a flight); null otherwise. day_start/day_end: daily sightseeing
hours only when the user states or implies them ("we sleep in" -> 10:30, "early starts" ->
08:00, "out until late"/"evenings too" -> 21:30); null otherwise. interests: short phrases such as
"royal history", "gothic churches", "famous landmarks", "gardens". must_see: place names the
user insists on. avoid_categories only from the allowed values. accessibility wheelchair when
anyone uses a wheelchair; walking keen when they want to walk a lot, low when the user or
anyone travelling with them dislikes or struggles with long walks, very_low when barely able.
cuisines: kinds of food the user wants to try ("British and Chinese food" -> british,
chinese). Needs captured by these fields must not be repeated in other_needs.
other_needs: every remaining need in the user's own words (e.g. "avoid crowds")."""

SELECT = """Choose and order London stops from the numbered candidates only, as JSON.
Pick about {count} stops in total for {days} day(s). Match the user's interests first;
famous places (higher popularity) only when they fit or the user wants landmarks/photos,
so different travellers do not all get the same postcard list. Never choose an avoided
category. Include every must_see candidate. For each pick give a short reason tied to the
user's own words and `minutes`: a realistic time on site for this traveller in this season
(an exterior-only photo stop such as Big Ben or a bridge is 15-25; major museums 120-180;
large parks 45-60; palaces whose interiors are closed are photo stops). Skip places a
visitor cannot enter or usefully see from outside when the `about` text says so (private
homes, offices, government venues, places that no longer stand) unless the user asks for
them. Do not add places that are not listed."""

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

        answer, used_in, used_out = self.service.model.structured(
            guard,
            instruction,
            data,
            schema,
            RUN_INPUT_BOUND["gemini"] - state["input_tokens"],
            6000 - state["output_tokens"],
            max_output=max_output,
        )
        return answer, {"input_tokens": used_in, "output_tokens": used_out}

    # ---- 1. understand --------------------------------------------------------------
    def understand(
        self, guard: Guard, messages: list[dict[str, str]], state: Mapping[str, Any]
    ) -> tuple[TripRequest, dict[str, int]]:
        today = datetime.now(UTC).date()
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
            except (ValueError, ValidationError):
                return []

        def keep(hit: Any, rank: int | None) -> None:
            key = str(hit.id)
            if key not in found:
                found[key] = entry(hit)
            if rank is not None:
                relevance[key] = min(relevance.get(key, 99), rank)

        must_see: dict[str, str | None] = {}
        for name in request.must_see:
            hits = run(name, 3)
            match = next(
                (
                    h
                    for h in hits
                    if name.casefold() in h.name.casefold() or h.name.casefold() in name.casefold()
                ),
                None,
            )
            must_see[name] = str(match.id) if match else None
            if match:
                keep(match, 0)
        for term in request.interests or ["famous landmarks"]:
            for rank, hit in enumerate(run(term, 20)):
                keep(hit, rank)
        for category, word in CATEGORY_WORDS.items():
            if category not in avoid:
                for hit in run(word, 8, [category]):
                    keep(hit, None)
        # The best-known eligible places in categories the interests name, ranked by
        # popularity and treated as relevant matches.
        # Also the best-known places whose sources mention the interest ("castles" finds
        # the Tower of London, catalogued as a museum; live, the castle category held
        # only minor castles).
        lists = [self.famous(london, 6, category=c) for c in interest_categories(request.interests)]
        lists += [
            self.famous(london, 6, mention=words)
            for words in map(mention_words, request.interests)
            if words
        ]
        for rows in lists:
            for rank, row in enumerate(r for r in rows if r["category"] not in avoid):
                key = str(row["entity_id"])
                if key not in found:
                    hit = self.resolve(row, run)
                    if hit is None:
                        continue
                    keep(hit, None)
                relevance[key] = min(relevance.get(key, 99), rank)
        with self.service.sessions() as db:
            rows = db.execute(
                select(Place.id, Place.popularity, Place.image).where(
                    Place.id.in_([uuid.UUID(k) for k in found])
                )
            ).all()
        for place_id, popularity, image in rows:
            found[str(place_id)]["popularity"] = popularity
            found[str(place_id)]["image"] = image
        pinned = [i for i in must_see.values() if i]
        matched = sorted(
            (k for k in relevance if k not in pinned),
            # Relevance in bands of five, then popularity: among similarly relevant
            # matches the well-known one wins (live: "bridges" ranked obscure suburban
            # bridges above Tower Bridge).
            key=lambda k: (relevance[k] // 5, -found[k].get("popularity", 0)),
        )
        popular = sorted(
            (k for k in found if k not in relevance and k not in pinned),
            key=lambda k: -found[k].get("popularity", 0),
        )
        order = pinned + matched[:18]
        order += [k for k in popular if k not in order]
        return [found[k] for k in order[:30]], must_see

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
    ) -> list[dict[str, Any]]:
        """Well-known eligible places near each day's centre, as extra candidates.

        The interest search can leave nothing worth adding near a day (live: a family
        day held only the Tower of London). Spares are offered "if time allows".
        """
        rows = [
            r
            for r in self.famous(london, 800)
            if str(r["entity_id"]) not in known
            and r["category"] not in avoid
            and r["category"] not in FILL_SKIP
            and int(r["popularity"] or 0) >= FILL_MIN_POPULARITY
            and (categories is None or r["category"] in categories)
        ]
        search = self.service.tools.search

        def run(query: str, limit: int, categories: list[str]) -> list[Any]:
            try:
                request = PlaceSearch(
                    query=query, destination_id=london, limit=limit, categories=categories
                )
                return list(search.search(request).results)
            except (ValueError, ValidationError):
                return []

        chosen: list[dict[str, Any]] = []
        for centre in centres:
            near = [
                r
                for r in rows
                if _metres(centre, (float(r["latitude"]), float(r["longitude"]))) <= FILL_RADIUS_M
            ][:per_centre]
            for row in near:
                if any(c["id"] == str(row["entity_id"]) for c in chosen):
                    continue
                hit = self.resolve(row, run)
                if hit is not None:
                    chosen.append({**entry(hit), "popularity": row["popularity"]})
        return chosen

    # ---- 3. select ------------------------------------------------------------------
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
    ) -> tuple[dict[str, Any], list[Need]]:
        today = datetime.now(UTC).date()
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
            # Dinner joins days that run past about 19:15; most indoor venues close earlier.
            "dinner_window": {"start": "18:30", "end": "20:30"},
            "indoor_until": f"{INDOOR_UNTIL:%H:%M}",
            # London stops are often 2+ km apart; public transport (TfL also returns
            # walk-only journeys for short hops) unless the user wants to walk.
            "mode": "walk" if request.walking == "keen" else "transit",
            "allow_estimated_walking": consent,
            "pace": "slow" if request.with_children else request.pace,
            "excluded_categories": list(request.avoid_categories),
            "must_see_ids": [i for i in must_see.values() if i],
            "accessibility_required": request.accessibility != "none",
            "max_walk_m_day": 1500 if very else 3000 if careful else 8000,
            "max_walk_m_leg": 400 if very else 800 if careful else 2000,
        }
        if not consent:
            needs.append(
                Need(
                    need="Travel between stops",
                    status="not_applied",
                    detail="Estimated travel was not allowed, so each day can hold only one "
                    "stop until real routes are available. Tick the travel-times box to allow it.",
                )
            )
        if careful:
            needs.append(
                Need(
                    need="Limited walking" if request.accessibility == "none" else "Accessibility",
                    status="partly",
                    detail="Public transport between stops (TfL, step-free preference when "
                    "accessibility is needed) and short walking limits. Step-free access at "
                    "each venue, station and restaurant is not verified.",
                )
            )
        moved, timing = arrival_departure(request, start, days, day_start, day_end)
        constraints.update(moved)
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
        if any("shop" in i.casefold() for i in request.interests):
            # Live: "shopping" was kept as an interest but no stop or need mentioned it.
            needs.append(
                Need(
                    need="Shopping",
                    status="partly",
                    detail="Shops, department stores and shopping streets are not in the "
                    "cultural catalogue; historic markets are offered where they fit a day.",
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
            NARRATE,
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
            tip = " ".join(str(row.get("photo_tip") or "").split())[:200]
            written.append(
                {
                    "n": n,
                    "place_id": by_n[n]["place_id"],
                    "name": by_n[n]["name"],
                    "why": " ".join(str(row.get("why", "")).split())[:320],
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
            "overview": " ".join(str(answer.get("overview", "")).split())[:700],
            "stops": written,
            "needs": checked,
            "sources": [{"s": s["s"], "text": s["text"][:200]} for s in sources],
        }, usage
