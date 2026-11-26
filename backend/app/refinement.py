"""Server-chosen follow-up actions after a live run produces a usable itinerary.

The model picks the trip; the server then fetches real legs for the scheduled days,
regenerates with those receipts, and looks up food near each meal break. Every
action is an ordinary allowlisted tool call, so validation, permissions, quotas,
budgets and receipts apply exactly as for model-chosen calls.
"""

import math
from typing import Any

REFINED_DAYS = 3  # Keeps a full refinement inside the 12-step / 20-request run limits.
MAX_ROUTE_POINTS = 5  # At most four legs per day (TfL needs one request per leg).
CLUSTER_SPLIT_M = 1500  # Areas closer than this may share a day without penalty.
OUTLIER_M = 5000  # A stop this far from its day's centre is dropped (unless a must-see).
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
    choices = []
    for day in snapshot.get("days", [])[:REFINED_DAYS]:
        visits = [v for v in _visits(day) if str(v.get("place_id")) in where]
        points = [where[str(v["place_id"])] for v in visits][:MAX_ROUTE_POINTS]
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
            },
        },
    }


def food_choices(
    snapshot: dict[str, Any], diet: list[str] | None = None, wheelchair: bool = False
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Restaurant searches near the visit before each refined day's meal break."""
    where = _coordinates(snapshot)
    choices = []
    for day in snapshot.get("days", [])[:REFINED_DAYS]:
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
                        if diet or wheelchair
                        else FOOD_RADIUS_KM,
                        "limit": 3,
                        **({"diet": list(diet)} if diet else {}),
                        **({"wheelchair": True} if wheelchair else {}),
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
    if days <= 1 or len(placed) <= 1:
        return [[s["id"] for s in placed]] if placed else []
    point = {s["id"]: (float(s["latitude"]), float(s["longitude"])) for s in placed}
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
    # Most important area first: the day holding the highest-priority stop.
    rank = {s["id"]: n for n, s in enumerate(placed)}
    return sorted((g for g in kept if g), key=lambda g: min(rank[i] for i in g))


def fill_groups(
    groups: list[list[str]],
    pool: list[dict[str, Any]],
    per_day: int,
    avoid: set[str] | None = None,
) -> list[list[str]]:
    """Top up thin days with retrieved candidates close to that day's first stop.

    Dropping far-away picks can leave a day with one or two stops; the pool holds
    other eligible, relevance-ranked candidates, so the nearest ones are added.
    """
    point = {
        c["id"]: (float(c["latitude"]), float(c["longitude"]))
        for c in pool
        if c.get("latitude") is not None and c.get("longitude") is not None
    }
    used = {i for g in groups for i in g} | (avoid or set())
    filled = [list(g) for g in groups]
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
                and _metres(point[i], point[group[0]]) <= OUTLIER_M
            ),
            key=lambda i: _metres(point[i], point[group[0]]),
        )
        for extra in near[: max(0, per_day - len(group))]:
            group.append(extra)
            used.add(extra)
    return filled
