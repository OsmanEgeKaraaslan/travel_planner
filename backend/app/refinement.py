"""Server-chosen follow-up actions after a live run produces a usable itinerary.

The model picks the trip; the server then fetches real legs for the scheduled days,
and regenerates with those receipts. Meal breaks are time blocks; the app does not
search restaurants for them (OpenStreetMap diet tags were too sparse to rely on). Every
action is an ordinary allowlisted tool call, so validation, permissions, quotas,
budgets and receipts apply exactly as for model-chosen calls.
"""

import math
from typing import Any

from app.planning import DEFAULT_MINUTES
from app.planning_contracts import MAX_PLAN_CANDIDATES

REFINED_DAYS = 3  # Keeps a full refinement inside the 12-step / 20-request run limits.
MAX_ROUTE_POINTS = 8  # The planner schedules at most eight visits a day.
# TfL needs one request per leg and allows 12 per run (agent_policy.CALL_CAPS), so
# legs are shared between the routed days: 5 each for one or two days, 4 for three.
TRANSIT_LEGS = 12
CLUSTER_SPLIT_M = 1500  # Areas closer than this may share a day without penalty.
OUTLIER_M = 5000  # A stop this far from its day's centre is dropped (unless a must-see).
SAME_SITE_M = 150  # Closer picks are one visit (live: White Tower beside Tower of London).
SPLIT_MIN_M = 800  # A crowded area is split into two days only if its ends are this far apart.
# Spare stops added near a day's centre: well-known places only. Nearest-first filling
# added a town (Brentford), an office block (Eighty Strand) and a lost castle.
FILL_RADIUS_M = 2000
FILL_MIN_POPULARITY = 10  # Wikidata sitelinks; the catalogue median is 2-12 per category
FILL_SKIP = frozenset({"neighborhood"})
TOP_PICKS = 3  # A lone stop among the model's first picks keeps its own day.


def _visits(day: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in day.get("items", []) if item.get("kind") == "visit"]


def _coordinates(snapshot: dict[str, Any]) -> dict[str, tuple[float, float]]:
    return {
        str(c["id"]): (float(c["latitude"]), float(c["longitude"]))
        for c in snapshot.get("candidates", [])
        if c.get("latitude") is not None and c.get("longitude") is not None
    }


def route_choices(snapshot: dict[str, Any], routable: bool) -> list[dict[str, Any]]:
    """One bounded route request per day with a sequence of planned connections."""
    constraints = snapshot["constraints"]
    mode = constraints.get("mode")
    if not routable or mode not in {"walk", "transit"}:
        return []
    where = _coordinates(snapshot)
    all_days = snapshot.get("days", [])
    days = [
        (day, [v for v in _visits(day) if str(v.get("place_id")) in where])
        for day in all_days
        if mode != "transit" or not day["date"].endswith("-12-25")
    ][:REFINED_DAYS]
    routed = (
        sum(bool(visits) and (len(visits) >= 2 or bool(day.get("legs"))) for day, visits in days)
        or 1
    )
    per_day = MAX_ROUTE_POINTS
    if mode == "transit":
        per_day = min(MAX_ROUTE_POINTS, TRANSIT_LEGS // routed + 1)
    choices = []
    for day, visits in days:
        if not visits:
            continue
        origin = (
            constraints.get("first_day_origin") if day is all_days[0] else None
        ) or constraints.get("start")
        destination = (
            constraints.get("last_day_destination") if day is all_days[-1] else None
        ) or constraints.get("end")
        capacity = per_day - bool(origin) - bool(destination)
        full = len(visits) <= capacity
        visits = visits[:capacity]
        points = [
            {"latitude": where[str(v["place_id"])][0], "longitude": where[str(v["place_id"])][1]}
            for v in visits
        ]
        if origin:
            points.insert(0, origin)
        if destination:
            points.append(destination)
        if len(points) < 2:
            continue
        arguments: dict[str, Any] = {
            "points": points,
            "mode": mode,
            "request": "legs",
        }
        if mode == "transit":
            leg_starts = {leg["to_id"]: leg["start"] for leg in day.get("legs", [])}
            departures = [
                leg_starts.get(target.get("id"), source["end"])
                for source, target in zip(visits, visits[1:], strict=False)
            ]
            if origin:
                departures.insert(0, leg_starts.get(visits[0].get("id"), visits[0]["start"]))
            if destination:
                departures.append(
                    leg_starts.get("end", visits[-1]["end"]) if full else visits[-1]["end"]
                )
            arguments["depart_at"] = departures[0]
            arguments["leg_departures"] = departures
            if constraints.get("require_verified_walking"):
                arguments["walking_cap_m"] = constraints["max_walk_m_leg"]
                arguments["walking_total_cap_m"] = constraints["max_walk_m_day"]
            if constraints.get("accessibility_required"):
                arguments["step_free"] = True
        choices.append({"tool": "calculate_routes", "arguments": arguments})
    return choices


def regenerate_choice(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """Rebuild with the scheduled stops kept on their days, so fetched legs apply.

    Re-planning from every candidate could swap stops or days and leave the new
    pairs on estimates; keeping each day's stops means the real legs fit them.
    """
    groups = [
        [str(item["place_id"]) for item in _visits(day) if item.get("place_id")]
        for day in snapshot.get("days", [])
    ]
    ids = [pid for group in groups for pid in group]
    if not 0 < len(ids) <= MAX_PLAN_CANDIDATES:
        return None
    return {
        "tool": "generate_or_optimize_itinerary",
        "arguments": {
            "action": "create",
            "create": {
                "constraints": snapshot["constraints"],
                "candidate_ids": ids,
                "day_groups": groups,
                # Fetched legs are directional; keep the order they were fetched in.
                "keep_order": True,
                # Keep the plan's estimated visit lengths; the catalogue has none.
                "visit_minutes": {
                    str(c["id"]): c["duration_minutes"]
                    for c in snapshot.get("candidates", [])
                    if str(c["id"]) in ids and c.get("duration_minutes")
                },
            },
        },
    }


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(lat)
    return math.hypot(dx, dy)


def same_site(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two catalogue entries for one visit: a part of a site, or the site twice."""
    first, second = str(a.get("name", "")).casefold(), str(b.get("name", "")).casefold()
    if first and first == second:
        return True
    # A district's name inside a place's name is not the same visit (scenario runs: the
    # "Wimbledon" district hid the Wimbledon Lawn Tennis Museum, Common and Windmill).
    district = "neighborhood" in {a.get("category"), b.get("category")}
    if not district and min(len(first), len(second)) >= 6 and (first in second or second in first):
        return True  # e.g. "Buckingham Palace Garden" next to "Buckingham Palace"
    try:
        here = (float(a["latitude"]), float(a["longitude"]))
        there = (float(b["latitude"]), float(b["longitude"]))
    except (KeyError, TypeError, ValueError):
        return False
    return _metres(here, there) < SAME_SITE_M


def distinct(stops: list[dict[str, Any]], must: set[str] | None = None) -> list[dict[str, Any]]:
    """Keep the first of each same-site pair (the model's order); must-sees always stay."""
    must = must or set()
    kept: list[dict[str, Any]] = []
    for stop in stops:
        if stop.get("id") in must or not any(same_site(stop, k) for k in kept):
            kept.append(stop)
    return kept


def area_groups(
    stops: list[dict[str, Any]], days: int, must: set[str] | None = None
) -> list[list[str]]:
    """Split ordered stops into one compact area per day (deterministic).

    Centres are the highest-priority stops at least CLUSTER_SPLIT_M apart; each stop
    joins its nearest centre without a capacity limit (equal-size days pushed
    neighbours of a central stop onto a far-away day in real runs). Stops more than
    OUTLIER_M from their centre are dropped unless they are must-sees; the planner
    already caps visits per day.
    """
    must = must or set()
    placed = [s for s in stops if s.get("latitude") is not None and s.get("longitude") is not None]
    if len(placed) <= 1:
        return [[s["id"] for s in placed]] if placed else []
    point = {s["id"]: (float(s["latitude"]), float(s["longitude"])) for s in placed}
    if days <= 1:
        # One day, one area: far picks are dropped as on longer trips (live single
        # days crossed ~6 km of London). 4 km was too tight: it left a family day with
        # the Tower of London alone. Must-sees always stay.
        # The centre is the pick with the most picks nearby, not simply the first: live,
        # a first pick in Richmond turned a "highlights" day into a Richmond day.
        densest = max(
            placed,
            key=lambda c: sum(_metres(point[c["id"]], point[o["id"]]) <= OUTLIER_M for o in placed),
        )
        centre = point[densest["id"]]
        return [
            [
                s["id"]
                for s in placed
                if s["id"] in must or _metres(point[s["id"]], centre) <= OUTLIER_M
            ]
        ]
    # Centres follow priority (the model's order), not distance: farthest-first made
    # low-priority outliers such as Kew a day's centre in real runs.
    seeds = [placed[0]["id"]]
    for stop in placed[1:]:
        if len(seeds) >= days:
            break
        if min(_metres(point[stop["id"]], point[c]) for c in seeds) >= CLUSTER_SPLIT_M:
            seeds.append(stop["id"])
    # Fixed centres (no k-means): moving centroids let an outlier pull a day around
    # itself and become its own day.
    groups: list[list[str]] = [[] for _ in seeds]
    for stop in placed:
        nearest = min(range(len(seeds)), key=lambda k: _metres(point[stop["id"]], point[seeds[k]]))
        far = _metres(point[stop["id"]], point[seeds[nearest]]) > OUTLIER_M
        if not far or stop["id"] in must:
            groups[nearest].append(stop["id"])
    kept = groups
    # A lone low-priority stop is not a day: drop it, then split the largest area so
    # the trip still uses every day (seen live: a second day with only one hospital).
    # Top picks and must-sees keep their own day; fill_groups tops it up later.
    rank = {s["id"]: n for n, s in enumerate(placed)}
    kept = [g for g in kept if len(g) > 1 or set(g) & must or rank[g[0]] < TOP_PICKS]
    while 0 < len(kept) < days:
        largest = max(kept, key=len)
        if len(largest) < 4:
            break
        anchor = largest[0]
        other = max(largest, key=lambda i: _metres(point[i], point[anchor]))
        if _metres(point[other], point[anchor]) < SPLIT_MIN_M:
            break
        first = [
            i
            for i in largest
            if _metres(point[i], point[anchor]) <= _metres(point[i], point[other])
        ]
        second = [i for i in largest if i not in first]
        kept.remove(largest)
        kept += [first, second]
    # Most important area first: the day holding the highest-priority stop.
    return sorted((g for g in kept if g), key=lambda g: min(rank[i] for i in g))


def fill_groups(
    groups: list[list[str]],
    pool: list[dict[str, Any]],
    per_day: int,
    avoid: set[str] | None = None,
    prefer: frozenset[str] = frozenset(),
) -> list[list[str]]:
    """Top up thin days with well-known retrieved candidates near that day's first stop.

    Dropping far-away picks can leave a day with one or two stops; the pool holds
    other eligible, relevance-ranked candidates. Within FILL_RADIUS_M the best-known
    are added first (nearest breaks ties); neighbourhoods and little-known entries
    are never added as spare stops. Categories in `prefer` come first (sights seen
    from outside when days run into the evening, after indoor venues close).
    """
    point = {
        c["id"]: (float(c["latitude"]), float(c["longitude"]))
        for c in pool
        if c.get("latitude") is not None and c.get("longitude") is not None
    }
    used = {i for g in groups for i in g} | (avoid or set())
    filled = [list(g) for g in groups]
    entry = {c["id"]: c for c in pool}
    seeds = [g[0] for g in filled if g and g[0] in point]

    def home(i: str) -> str:
        # A candidate may only fill the day whose centre is nearest to it.
        return min(seeds, key=lambda c: _metres(point[i], point[c]))

    for group in filled:
        if not group or group[0] not in point:
            continue
        near = sorted(
            (
                i
                for i in point
                if i not in used
                and home(i) == group[0]
                and _metres(point[i], point[group[0]]) <= FILL_RADIUS_M
                and entry[i].get("category") not in FILL_SKIP
                and _usable(entry[i])
            ),
            key=lambda i: (
                entry[i].get("category") not in prefer,
                *filler_rank(entry[i])[:3],
                _metres(point[i], point[group[0]]),
                filler_rank(entry[i])[3],
            ),
        )
        for extra in near:
            if len(group) >= per_day:
                break
            if any(same_site(entry[extra], entry[i]) for i in group if i in entry):
                continue
            group.append(extra)
            used.add(extra)
    return filled


# Long indoor visits; about three fit a day (live: a day of six museums kept two
# and ended at 16:00).
HEAVY = frozenset({"museum", "castle", "palace", "garden"})
MAX_HEAVY = 3
THIN_RADIUS_M = 4000  # a day short of stops looks this far from its first stop
TRAVEL_MINUTES = 25  # rough time between stops when estimating whether a day is full
EVENING_GROUP = 3  # stops on an evening-only arrival day
EVENING_RADIUS_M = 2000


# Venues that fill a day only when they match an interest: a theatre building is no
# visit outside a show (scenario runs: the Almeida and the Old Vic "if time allows").
# Wax museums, stadiums, cricket grounds and teams are excluded by type upstream
# (`trip_pipeline.NOT_A_FILLER`). Excluding every unmatched museum and attraction as
# well shortened days (a Wembley day kept one stop without the nearby Hindu temple).
WANTED_ONLY = frozenset({"theatre"})


# Little-known museums are small (a windmill, a local history room): two hours each
# (the museum default) left one-stop afternoons in scenario runs.
SMALL_MUSEUM_MINUTES = 60


def usual_minutes(entry: dict[str, Any]) -> int | None:
    """A shorter visit estimate for little-known museums; None keeps the default."""
    if (
        entry.get("category") == "museum"
        and int(entry.get("popularity") or 0) < FILL_MIN_POPULARITY
    ):
        return SMALL_MUSEUM_MINUTES
    return None


def _usable(entry: dict[str, Any]) -> bool:
    return (
        entry.get("latitude") is not None
        and entry.get("longitude") is not None
        and (int(entry.get("popularity") or 0) >= FILL_MIN_POPULARITY or bool(entry.get("guide")))
        and (bool(entry.get("matches")) or entry.get("category") not in WANTED_ONLY)
    )


GUIDE_BONUS = 15  # a travel-guide listing counts like this many extra sitelinks


# Places people go into or spend time at; other categories are quick exterior stops.
VISITED = frozenset(
    {
        "museum",
        "park",
        "garden",
        "market",
        "palace",
        "castle",
        "church",
        "theatre",
        "archaeological_site",
        "tourist_attraction",
    }
)


def filler_rank(entry: dict[str, Any]) -> tuple[bool, bool, bool, int]:
    """Fillers: interest match, then travel-guide listing, then a place to go into.

    Popularity only breaks ties (live: fame alone brought the BT Tower, Downing Street
    and Pimlico; Wikidata sitelinks measure how known a place is, not whether there is
    anything to visit). Across London the guide is only a bounded bonus (GUIDE_BONUS),
    because ranking it strictly first filled a "highlights" day with Richmond.
    """
    return (
        not entry.get("matches"),
        not entry.get("guide"),
        entry.get("category") not in VISITED,
        -int(entry.get("popularity") or 0),
    )


def balance_groups(
    groups: list[list[str]],
    pool: list[dict[str, Any]],
    per_day: int,
    outdoor: frozenset[str],
    evening_stops: int,
    must: set[str] | None = None,
    minutes: dict[str, int] | None = None,
    capacity: int = 0,
) -> list[list[str]]:
    """Keep each day feasible, fill its time and give evenings something to see.

    At most MAX_HEAVY long indoor visits stay per day (must-sees always stay). Days that
    run past indoor closing time get up to `evening_stops` well-known sights seen from
    outside (live: evenings after 17:00 were empty because a day held only museums).
    A day whose estimated visits and travel do not fill `capacity` minutes is topped up
    with well-known places near its first stop, within 2 km and then 4 km (live: a
    family day at Crystal Palace ended at 13:15 with two stops).
    """
    must = must or set()
    minutes = minutes or {}
    entry = {c["id"]: c for c in pool}
    used = {i for g in groups for i in g}

    def length(i: str) -> int:
        category = str(entry.get(i, {}).get("category"))
        return (
            minutes.get(i) or usual_minutes(entry.get(i, {})) or DEFAULT_MINUTES.get(category, 60)
        )

    def nearby(
        centre: tuple[float, float], radius: float, categories: frozenset[str] | None
    ) -> list[dict[str, Any]]:
        return sorted(
            (
                c
                for c in pool
                if c["id"] not in used
                and (categories is None or c.get("category") in categories)
                and c.get("category") not in FILL_SKIP
                and _usable(c)
                and _metres(centre, (float(c["latitude"]), float(c["longitude"]))) <= radius
            ),
            key=lambda option: (
                *filler_rank(option)[:3],
                _metres(centre, (float(option["latitude"]), float(option["longitude"]))),
                filler_rank(option)[3],
            ),
        )

    balanced = []
    for group in groups:
        heavy = 0
        kept = []
        for i in group:
            if entry.get(i, {}).get("category") in HEAVY:
                if heavy >= MAX_HEAVY and i not in must:
                    continue
                heavy += 1
            kept.append(i)
        anchor = entry.get(kept[0]) if kept else None
        if not anchor or anchor.get("latitude") is None or anchor.get("longitude") is None:
            balanced.append(kept)
            continue
        centre = (float(anchor["latitude"]), float(anchor["longitude"]))

        def add(kept: list[str], option: dict[str, Any], make_room: bool) -> bool:
            if any(same_site(option, entry[i]) for i in kept if i in entry):
                return False
            if len(kept) >= per_day:
                if not make_room:
                    return False
                # Make room: the last non-must long indoor visit gives way.
                spare = [i for i in kept if entry.get(i, {}).get("category") in HEAVY]
                spare = [i for i in spare if i not in must][-1:]
                if not spare or len(kept) - 1 < 2:
                    return False
                kept.remove(spare[0])
            kept.append(option["id"])
            used.add(option["id"])
            return True

        have = sum(entry.get(i, {}).get("category") in outdoor for i in kept)
        for option in nearby(centre, FILL_RADIUS_M, outdoor) if evening_stops else []:
            if have >= evening_stops:
                break
            have += add(kept, option, make_room=True)
        for radius in (FILL_RADIUS_M, THIN_RADIUS_M):
            for option in nearby(centre, radius, VISITED):
                if sum(length(i) + TRAVEL_MINUTES for i in kept) >= capacity:
                    break
                add(kept, option, make_room=False)
        balanced.append(kept)
    return balanced


def evening_group(
    pool: list[dict[str, Any]], groups: list[list[str]], outdoor: frozenset[str]
) -> list[str]:
    """An arrival evening: the best-known nearby sights seen from outside.

    Live: a 16:00 landing gave the first evening a whole area of museums, so nothing
    fitted after 17:00, the evening held only dinner and the Tower of London was lost.
    Full areas now go to full days; the evening gets its own few outdoor stops.
    """
    used = {i for g in groups for i in g}
    options = sorted(
        (
            c
            for c in pool
            if c["id"] not in used
            and c.get("category") in outdoor
            and c.get("category") not in FILL_SKIP
            and _usable(c)
        ),
        key=filler_rank,
    )
    if not options:
        return []
    anchor = options[0]
    centre = (float(anchor["latitude"]), float(anchor["longitude"]))
    chosen: list[dict[str, Any]] = []
    for option in options:
        if len(chosen) >= EVENING_GROUP:
            break
        where = (float(option["latitude"]), float(option["longitude"]))
        if _metres(centre, where) > EVENING_RADIUS_M:
            continue
        if any(same_site(option, c) for c in chosen):
            continue
        chosen.append(option)
    return [c["id"] for c in chosen]


def settle_groups(
    groups: list[list[str]],
    pool: list[dict[str, Any]],
    per_day: int,
    days: int,
    must: set[str] | None = None,
    prefer: frozenset[str] = frozenset(),
) -> list[list[str]]:
    """Fill thin days, then dissolve days still holding a single non-must stop.

    A far top pick with nothing eligible nearby (live: Romford Market, Greenwich
    Hospital) otherwise becomes a whole day with one stop. Its day is given back to
    the busiest area, which is split and filled again.
    """
    must = must or set()
    point = {
        c["id"]: (float(c["latitude"]), float(c["longitude"]))
        for c in pool
        if c.get("latitude") is not None and c.get("longitude") is not None
    }
    filled = fill_groups(groups, pool, per_day, prefer=prefer)
    kept = [g for g in filled if len(g) > 1 or set(g) & must]
    if len(kept) == len(filled) or not kept:
        return filled
    while len(kept) < days:
        largest = max(kept, key=len)
        anchor = largest[0]
        far = [i for i in largest if i in point and anchor in point]
        if len(largest) < 4 or not far:
            break
        other = max(far, key=lambda i: _metres(point[i], point[anchor]))
        if _metres(point[other], point[anchor]) < SPLIT_MIN_M:
            break
        first = [
            i
            for i in largest
            if i not in point or _metres(point[i], point[anchor]) <= _metres(point[i], point[other])
        ]
        kept.remove(largest)
        kept += [first, [i for i in largest if i not in first]]
    return fill_groups(kept, pool, per_day, prefer=prefer)
