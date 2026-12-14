"""Conservative normalization of prior metered receipts; never execute providers here."""

import math
import re
from datetime import date, time
from typing import Any
from zoneinfo import ZoneInfo

from app.planning import RouteMatrix
from app.planning_contracts import Candidate, Hours, LocalWindow, RouteFact, TripConstraints

LONDON_TZ = ZoneInfo("Europe/London")

WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)"
DAYS = re.compile(rf"{DAY}(?:-{DAY})?(?:,{DAY}(?:-{DAY})?)*")
TIMES = re.compile(r"\d{2}:\d{2}-\d{2}:\d{2}(?:,\d{2}:\d{2}-\d{2}:\d{2}){0,3}")
CLOSED_DATES = re.compile(
    rf"({'|'.join(MONTHS)}) (\d{{1,2}})(?:-(\d{{1,2}}))?(?:,(\d{{1,2}})(?:-(\d{{1,2}}))?)*"
    r" (?:off|closed)"
)

MONTH = "|".join(MONTHS)
MONTH_RULE = re.compile(rf"((?:{MONTH})(?:-(?:{MONTH}))?(?:,(?:{MONTH})(?:-(?:{MONTH}))?)*) (.+)")


def _months(spec: str) -> set[int]:
    """Months of a spec such as "Oct-Feb" or "Mar-Apr,Sep"; ranges may wrap the year."""
    months: set[int] = set()
    for part in spec.split(","):
        first, _, last = part.partition("-")
        start, end = MONTHS.index(first), MONTHS.index(last or first)
        months.update((start + n) % 12 + 1 for n in range((end - start) % 12 + 1))
    return months


def _clock(value: str) -> time:
    return time(23, 59) if value == "24:00" else time.fromisoformat(value)


def _weekdays(spec: str) -> list[int]:
    """Days of a spec such as "Sa-Th" or "Mo,We-Fr"; ranges may wrap past Sunday.

    Public/school holiday tokens (PH, SH) are skipped: holiday opening always stays
    unverified in planning.
    """
    days: list[int] = []
    for part in spec.split(","):
        first, _, last = part.partition("-")
        if first in {"PH", "SH"} or last in {"PH", "SH"}:
            continue
        start, end = WEEKDAYS.index(first), WEEKDAYS.index(last or first)
        days += [(start + n) % 7 for n in range((end - start) % 7 + 1)]
    return days


def _closures(rule: str, dates: list[date]) -> list[date] | None:
    """Trip dates closed by a rule such as "Dec 24-26 off"; None if not such a rule."""
    match = CLOSED_DATES.fullmatch(rule)
    if not match:
        return None
    month = MONTHS.index(match[1]) + 1
    numbers = rule.split(" ")[1]
    closed: set[int] = set()
    for part in numbers.split(","):
        first, _, last = part.partition("-")
        closed.update(range(int(first), int(last or first) + 1))
    return [d for d in dates if d.month == month and d.day in closed]


def normalize_hours(fact: dict[str, Any], dates: list[date] | None = None) -> Hours:
    """Weekly OpenStreetMap-style hours; holiday opening always stays unverified.

    Supported: "24/7", day lists and ranges (wrapping, e.g. "Sa-Th"), up to four time
    ranges, rules without days (every day), "off"/"closed", later rules overriding
    earlier ones for their days, and closed dates ("Dec 24-26 off") applied to the
    given trip dates. Public/school holiday rules are skipped. Anything else (comments,
    sunrise, week numbers, "+") makes the whole value unknown: no guessing.
    """
    if fact.get("evidence") not in {"official_checked", "provider_reported"}:
        return Hours()
    values = fact.get("value")
    citations = [c["url"] for c in fact.get("citations", []) if isinstance(c.get("url"), str)]
    if not citations or not isinstance(values, list) or len(set(map(str, values))) != 1:
        return Hours()
    if not isinstance(values[0], str) or len(values[0]) > 500:
        return Hours()
    weekly: dict[int, list[LocalWindow]] = {}
    dated: dict[date, list[LocalWindow]] = {}
    try:
        for raw in values[0].split(";"):
            rule = " ".join(raw.split()).replace(", ", ",")
            if not rule:
                continue
            closed = _closures(rule, dates or [])
            if closed is not None:
                dated.update({d: [] for d in closed})
                continue
            seasonal = MONTH_RULE.fullmatch(rule)
            if seasonal:
                # "Oct-Feb 06:00-18:00": used when every trip date is in those months,
                # skipped when none is; a trip spanning the change stays unknown.
                rest = seasonal[2]
                if not re.match(r"\d{2}:\d{2}|[A-Z][a-z]|off\b|closed\b", rest):
                    return Hours()  # e.g. "Apr 03-Sep 24 ...": date ranges are not read.
                inside = {d.month in _months(seasonal[1]) for d in dates or []}
                if inside != {True}:
                    if inside == {False}:
                        continue
                    return Hours()
                rule = rest
            if rule == "24/7":
                weekly.update({d: [LocalWindow(start=time(0), end=time(23, 59))] for d in range(7)})
                continue
            spec, _, when = rule.partition(" ")
            if not when:
                spec, when = "Mo-Su", spec
            if not DAYS.fullmatch(spec):
                return Hours()  # Week numbers, months, comments or other syntax.
            if when in {"off", "closed"}:
                windows: list[LocalWindow] = []
            elif TIMES.fullmatch(when):
                windows = [
                    LocalWindow(start=_clock(a), end=_clock(b))
                    for a, b in (part.split("-") for part in when.split(","))
                ]
            else:
                return Hours()  # "+", sunrise, quoted comments: no guessing.
            for weekday in _weekdays(spec):
                weekly[weekday] = windows  # OSM: a later rule overrides earlier days.
        if not weekly or not any(weekly.values()):
            # Nothing open on any day ("closed" alone, live: Royal Observatory) is more
            # likely a temporary or mistaken tag than a fact to plan around.
            return Hours()
        return Hours(
            weekly=weekly,
            dated=dated,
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
    for key, anchor in (
        ("start", c.start),
        ("end", c.end),
        ("start", c.first_day_origin),
        ("end", c.last_day_destination),
    ):
        if anchor:
            ids = points.setdefault((anchor.latitude, anchor.longitude), [])
            if key not in ids:
                ids.append(key)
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
                        segments=leg.get("segments", []),
                        requested_at=leg.get("requested_at"),
                        step_free_requested=leg.get("step_free_requested", False),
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
                            if fact.requested_at:
                                matrix[a, b, fact.requested_at.astimezone(LONDON_TZ).date()] = fact
                            else:
                                matrix[a, b] = fact
                except (KeyError, TypeError, ValueError, IndexError):
                    continue
    return matrix
