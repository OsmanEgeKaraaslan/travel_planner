"""Server-chosen follow-up actions after a live run produces a usable itinerary.

The model picks the trip; the server then fetches real legs for the scheduled days,
regenerates with those receipts, and looks up food near each meal break. Every
action is an ordinary allowlisted tool call, so validation, permissions, quotas,
budgets and receipts apply exactly as for model-chosen calls.
"""

import math
from typing import Any

REFINED_DAYS = 3  # Keeps a full refinement inside the 12-step / 20-request run limits.
MAX_ROUTE_POINTS = 6  # The planner schedules at most six visits a day.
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
FOOD_RADIUS_KM = 0.8
FILTERED_RADIUS_KM = 1.5
# Halal/kosher tags are rare in OpenStreetMap (4 halal places within 1.5 km of Covent
# Garden, checked live), so those searches go wider; Restaurants allows up to 3 km.
SPARSE_DIETS = frozenset({"halal", "kosher"})
SPARSE_RADIUS_KM = 3.0


def _visits(day: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in day.get("items", []) if item.get("kind") == "visit"]


def _coordinates(snapshot: dict[str, Any]) -> dict[str, tuple[float, float]]:
    return {
        str(c["id"]): (float(c["latitude"]), float(c["longitude"]))
        for c in snapshot.get("candidates", [])
        if c.get("latitude") is not None and c.get("longitude") is not None
    }


def route_choices(snapshot: dict[str, Any], routable: bool) -> list[dict[str, Any]]:
    """One calculate_routes call per refined day that has at least two visits."""
    mode = snapshot["constraints"].get("mode")
    if not routable or mode not in {"walk", "transit"}:
        return []
    where = _coordinates(snapshot)
    days = [
        [v for v in _visits(day) if str(v.get("place_id")) in where]
        for day in snapshot.get("days", [])[:REFINED_DAYS]
    ]
    routed = sum(len(v) >= 2 for v in days) or 1
    per_day = MAX_ROUTE_POINTS
    if mode == "transit":
        per_day = min(MAX_ROUTE_POINTS, TRANSIT_LEGS // routed + 1)
    choices = []
    for visits in days:
        points = [where[str(v["place_id"])] for v in visits][:per_day]
        if len(points) < 2:
            continue
        arguments: dict[str, Any] = {
            "points": [{"latitude": lat, "longitude": lon} for lat, lon in points],
            "mode": mode,
            "request": "legs",
        }
        if mode == "transit":
            arguments["depart_at"] = visits[0]["end"]  # Leaving the first stop.
            if snapshot["constraints"].get("accessibility_required"):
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
    ids = [pid for group in groups for pid in group][:30]
    if not ids:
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


def food_choices(
    snapshot: dict[str, Any],
    diet: list[str] | None = None,
    wheelchair: bool = False,
    cuisines: list[str] | None = None,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Restaurant searches near the visit before each refined day's meal break.

    Requested cuisines are used one per day in turn (one meal break a day).
    """
    where = _coordinates(snapshot)
    choices = []
    for number, day in enumerate(snapshot.get("days", [])[:REFINED_DAYS]):
        cuisine = cuisines[number % len(cuisines)] if cuisines else None
        items = day.get("items", [])
        meal = next((i for i, item in enumerate(items) if item.get("kind") == "break"), None)
        if meal is None:
            continue
        before = [
            item
            for item in items[:meal]
            if item.get("kind") == "visit" and str(item.get("place_id")) in where
        ]
        after = [
            item
            for item in items[meal + 1 :]
            if item.get("kind") == "visit" and str(item.get("place_id")) in where
        ]
        anchor = (before[-1:] or after[:1] or [None])[0]
        if anchor is None:
            continue
        lat, lon = where[str(anchor["place_id"])]
        near = {
            "date": day["date"],
            "day_id": str(day.get("id")),
            "near_place": anchor["name"],
            "meal_start": items[meal]["start"],
            **({"cuisine": cuisine} if cuisine else {}),
        }
        choices.append(
            (
                {
                    "tool": "search_restaurants",
                    "arguments": {
                        "latitude": lat,
                        "longitude": lon,
                        # Filtered tags are sparse (e.g. halal), so filtered searches go wider.
                        "km": SPARSE_RADIUS_KM
                        if SPARSE_DIETS & set(diet or [])
                        else FILTERED_RADIUS_KM
                        if diet or wheelchair or cuisine
                        else FOOD_RADIUS_KM,
                        "limit": 3,
                        **({"diet": list(diet)} if diet else {}),
                        **({"wheelchair": True} if wheelchair else {}),
                        **({"cuisine": cuisine} if cuisine else {}),
                    },
                },
                near,
            )
        )
    return choices


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(lat)
    return math.hypot(dx, dy)


def same_site(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two catalogue entries for one visit: a part of a site, or the site twice."""
    first, second = str(a.get("name", "")).casefold(), str(b.get("name", "")).casefold()
    if min(len(first), len(second)) >= 6 and (first in second or second in first):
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
        centre = point[placed[0]["id"]]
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
) -> list[list[str]]:
    """Top up thin days with well-known retrieved candidates near that day's first stop.

    Dropping far-away picks can leave a day with one or two stops; the pool holds
    other eligible, relevance-ranked candidates. Within FILL_RADIUS_M the best-known
    are added first (nearest breaks ties); neighbourhoods and little-known entries
    are never added as spare stops.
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
                and int(entry[i].get("popularity") or 0) >= FILL_MIN_POPULARITY
            ),
            key=lambda i: (
                -int(entry[i].get("popularity") or 0),
                _metres(point[i], point[group[0]]),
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


def settle_groups(
    groups: list[list[str]],
    pool: list[dict[str, Any]],
    per_day: int,
    days: int,
    must: set[str] | None = None,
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
    filled = fill_groups(groups, pool, per_day)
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
    return fill_groups(kept, pool, per_day)
