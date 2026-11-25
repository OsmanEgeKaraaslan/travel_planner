"""Server-chosen follow-up actions after a live run produces a usable itinerary.

The model picks the trip; the server then fetches real legs for the scheduled days,
regenerates with those receipts, and looks up food near each meal break. Every
action is an ordinary allowlisted tool call, so validation, permissions, quotas,
budgets and receipts apply exactly as for model-chosen calls.
"""

from typing import Any

REFINED_DAYS = 3  # Keeps a full refinement inside the 12-step / 20-request run limits.
MAX_ROUTE_POINTS = 5  # At most four legs per day (TfL needs one request per leg).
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
    """Rebuild from the same constraints and candidates; route receipts now apply."""
    ids = [str(c["id"]) for c in snapshot.get("candidates", [])][:30]
    if not ids:
        return None
    return {
        "tool": "generate_or_optimize_itinerary",
        "arguments": {
            "action": "create",
            "create": {"constraints": snapshot["constraints"], "candidate_ids": ids},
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
