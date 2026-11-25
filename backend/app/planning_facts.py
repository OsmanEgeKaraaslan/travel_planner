"""Conservative normalization of prior metered receipts; never execute providers here."""

import math
import re
from datetime import time
from typing import Any

from app.planning import RouteMatrix
from app.planning_contracts import Candidate, Hours, LocalWindow, RouteFact, TripConstraints

WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


def normalize_hours(fact: dict[str, Any]) -> Hours:
    """Only a small unambiguous weekly subset; holiday opening always stays unverified."""
    if fact.get("evidence") not in {"official_checked", "provider_reported"}:
        return Hours()
    values = fact.get("value")
    citations = [c["url"] for c in fact.get("citations", []) if isinstance(c.get("url"), str)]
    if not citations or not isinstance(values, list) or len(set(map(str, values))) != 1:
        return Hours()
    if not isinstance(values[0], str) or len(values[0]) > 500:
        return Hours()
    weekly: dict[int, list[LocalWindow]] = {}
    try:
        for rule in values[0].split(";"):
            match = re.fullmatch(
                r"\s*(Mo|Tu|We|Th|Fr|Sa|Su)(?:-(Mo|Tu|We|Th|Fr|Sa|Su))?\s+"
                r"(?:(\d{2}:\d{2})-(\d{2}:\d{2})|(off))\s*",
                rule,
            )
            if not match:
                return Hours()  # No guessing complex rules, PH, 24/7 or quoted exceptions.
            first, last = WEEKDAYS.index(match[1]), WEEKDAYS.index(match[2] or match[1])
            if last < first:
                return Hours()
            windows = (
                []
                if match[5]
                else [
                    LocalWindow(
                        start=time.fromisoformat(match[3]), end=time.fromisoformat(match[4])
                    )
                ]
            )
            for weekday in range(first, last + 1):
                if weekday in weekly:
                    return Hours()  # Multiple/overlapping rules need a richer provider parser.
                weekly[weekday] = windows
        return Hours(
            weekly=weekly,
            evidence="provider_reported",
            citations=citations[:10],
            attribution=[
                str(c["attribution"]) for c in fact.get("citations", []) if c.get("attribution")
            ][:10],
        )
    except (ValueError, IndexError, TypeError):
        return Hours()


def apply_receipts(
    candidates: list[Candidate], c: TripConstraints, receipts: list[dict[str, Any]]
) -> RouteMatrix:
    """Map exact route-request coordinates to catalogue IDs, preserving direction/missingness."""
    by_id = {str(v.id): v for v in candidates}
    points: dict[tuple[float, float], list[str]] = {}
    for v in candidates:
        points.setdefault((v.latitude, v.longitude), []).append(str(v.id))
    if c.start:
        points.setdefault((c.start.latitude, c.start.longitude), []).append("start")
    if c.end:
        points.setdefault((c.end.latitude, c.end.longitude), []).append("end")
    matrix: RouteMatrix = {}
    for receipt in receipts:
        data = receipt.get("data") or {}
        if receipt.get("status") not in {"ok", "partial"} or receipt.get("mode") != "live":
            continue
        if receipt.get("provider") == "geoapify":
            for place in data.get("places", []):
                candidate = by_id.get(place.get("place_id"))
                if candidate:
                    candidate.hours = normalize_hours(place.get("reported_schedule") or {})
        elif receipt.get("provider") in {"ors", "tfl"} and data.get("profile") == c.mode:
            coordinates = data.get("points", [])
            for leg in data.get("legs", []):
                try:
                    source, target = coordinates[leg["from"]], coordinates[leg["to"]]
                    duration, distance = leg["duration_s"], leg["distance_m"]
                    if duration.get("evidence") != "provider_reported":
                        continue
                    if distance.get("evidence") not in {"provider_reported", "unknown"}:
                        continue
                    fact = RouteFact(
                        duration_s=None
                        if duration["value"] is None
                        else math.ceil(duration["value"]),
                        distance_m=None
                        if distance["value"] is None
                        else math.ceil(distance["value"]),
                        unreachable=duration["value"] is None,
                        evidence="provider_reported",
                        citations=[v["url"] for v in duration.get("citations", [])][:10],
                        attribution=[
                            str(v["attribution"])
                            for v in duration.get("citations", [])
                            if v.get("attribution")
                        ][:10],
                    )
                    for a in points.get((source["latitude"], source["longitude"]), []):
                        for b in points.get((target["latitude"], target["longitude"]), []):
                            matrix[a, b] = fact
                except (KeyError, TypeError, ValueError, IndexError):
                    continue
    return matrix
