"""Bounded deterministic insertion and narrow edits; validation never trusts placement."""

import math
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.agent_contracts import JourneySegment
from app.planning_contracts import (
    MAX_PLAN_CANDIDATES,
    Candidate,
    ChangedItem,
    Day,
    EditRequest,
    Issue,
    Item,
    Leg,
    RouteFact,
    Snapshot,
    Totals,
    TripConstraints,
    TripDiff,
    ValidationReport,
)
from app.planning_time import TimeClarification, instant, interval, opening_intervals, sunset
from app.visit_evidence import EXTERIOR

RouteMatrix = dict[tuple[str, str] | tuple[str, str, date], RouteFact]
ASSUMPTIONS = [
    "Visit durations use category/pace estimates unless supported; entry buffer is 10 min.",
    "Travel includes a 15% time buffer plus 5 min per nonzero leg; geometry is unavailable.",
    "Walking totals cover connecting legs only; walking inside venues is unknown.",
    "Meals are unbooked time blocks, not restaurant availability or dietary verification.",
    "No ticket inventory, purchase or reservation is implied. No currency conversion is performed.",
    f"At most {MAX_PLAN_CANDIDATES} candidates, eight visits/day and 200 evaluations/day; "
    "not globally optimal.",
]


class PlanningConflict(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + (
        math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 12742017.6 * math.asin(math.sqrt(min(1, h)))


# Category defaults when no venue- or plan-specific estimate exists. Exteriors such
# as bridges, squares and monuments are short photo stops, not hour-long visits.
DEFAULT_MINUTES = {
    "museum": 120,
    "castle": 120,
    "palace": 60,
    "historic_building": 60,
    "church": 45,
    "park": 60,
    "garden": 60,
    "neighborhood": 75,
    "market": 60,
    "tourist_attraction": 60,
    "street": 30,
    "theatre": 45,
    "archaeological_site": 40,
    "monument": 25,
    "tower": 25,
    "square": 25,
    "bridge": 20,
}
# Short stops (bridges, squares) let a long day hold more than six visits (live: a
# 07:00 photographer's six stops ended at 12:20 and the afternoon stayed empty).
MAX_VISITS = 8

# Seen from outside, so the evening rule (TripConstraints.indoor_until) does not apply.
EVENING_OUTDOOR = EXTERIOR
EVENING_ASSUMPTION = (
    "Indoor visits with unchecked hours end by {time}; later stops are sights seen from outside."
)
MORNING_ASSUMPTION = "Indoor visits with unchecked hours start from {time}."
# Parks without published hours are open from the day's start until dusk, not until the
# indoor cutoff (scenario runs: a June afternoon in Cannizaro Park was refused at 17:00).
DUSK_CLOSING = frozenset({"park"})
DUSK_ASSUMPTION = "Parks with unchecked hours are planned to end by sunset."

CLOSED_ASSUMPTION = "On {dates} most indoor venues are closed; only outdoor sights are planned."


def after_indoor_cutoff(
    item: Item, candidate: Candidate, windows: list[Any], c: TripConstraints, day: date
) -> bool:
    """Whether an indoor visit runs past the evening cutoff or falls on a closed date."""
    if item.fixed or exterior_visit(candidate) or candidate.category in EVENING_OUTDOOR:
        return False
    if day in c.closed_dates and candidate.category != "park" and day not in candidate.hours.dated:
        return True  # weekly hours do not cover holiday closures
    if windows:
        return False
    if candidate.category in DUSK_CLOSING:
        return item.end > sunset(day, candidate.latitude, candidate.longitude)
    if c.indoor_from and item.start < instant(day, c.indoor_from, c.timezone):
        return True
    return bool(c.indoor_until) and item.end > instant(day, c.indoor_until, c.timezone)


# Bounds for model-suggested visit lengths, by category (minutes).
VISIT_BOUNDS = {
    "museum": (45, 240),
    "castle": (60, 240),
    "palace": (20, 180),
    "historic_building": (20, 150),
    "church": (15, 90),
    "park": (20, 120),
    "garden": (30, 150),
    "neighborhood": (30, 120),
    "market": (30, 90),
    "tourist_attraction": (20, 150),
    "street": (15, 120),
    "theatre": (15, 150),
    "archaeological_site": (15, 90),
    "monument": (10, 45),
    "tower": (10, 120),
    "square": (10, 45),
    "bridge": (10, 40),
}


def bounded_minutes(category: str, minutes: int) -> int:
    low, high = VISIT_BOUNDS.get(category, (15, 180))
    return max(low, min(high, int(minutes)))


def visit(candidate: Candidate, c: TripConstraints, trip: uuid.UUID) -> Item:
    minutes = candidate.duration_minutes
    if minutes is None:
        base = DEFAULT_MINUTES.get(candidate.category, 60)
        minutes = math.ceil(base * {"slow": 1.25, "normal": 1, "fast": 0.75}[c.pace])
    exterior = candidate.visit_kind in {"event_venue", "exterior"}
    if exterior:
        minutes = min(minutes, 30)
    buffer = 0 if exterior else 10
    start = instant(c.date_from, c.daily_window.start, c.timezone)
    return Item(
        id=uuid.uuid5(trip, str(candidate.id)),
        kind="visit",
        place_id=candidate.id,
        name=candidate.name,
        visit_kind=candidate.visit_kind,
        start=start,
        end=start + timedelta(minutes=minutes + buffer),
        entry_buffer_minutes=buffer,
        duration_evidence=(
            candidate.duration_evidence
            if candidate.duration_minutes and not exterior
            else "estimated"
        ),
        price_pence=(
            candidate.price_pence * c.adults
            if not exterior and candidate.price_pence is not None
            else None
        ),
        price_evidence="unknown" if exterior else candidate.price_evidence,
        citations=candidate.citations,
        sources=candidate.sources,
    )


def exterior_visit(candidate: Candidate) -> bool:
    return candidate.visit_kind in {"event_venue", "exterior"}


def route(
    source: str,
    target: str,
    a: tuple[float, float],
    b: tuple[float, float],
    c: TripConstraints,
    matrix: RouteMatrix,
    depart_at: datetime,
) -> RouteFact:
    local_date = depart_at.astimezone(ZoneInfo(c.timezone)).date()
    fact = matrix.get((source, target, local_date)) or matrix.get((source, target))
    if fact and fact.unreachable:
        raise PlanningConflict("UNREACHABLE")
    if (
        fact
        and fact.requested_at is not None
        and (
            abs(depart_at - fact.requested_at) > timedelta(minutes=30)
            or depart_at.astimezone(ZoneInfo(c.timezone)).date()
            != fact.requested_at.astimezone(ZoneInfo(c.timezone)).date()
        )
    ):
        fact = None
    if fact and fact.duration_s is not None and (c.mode != "walk" or fact.distance_m is not None):
        return fact
    if c.mode not in {"walk", "transit"} or not c.allow_estimated_walking:
        raise PlanningConflict("ROUTE_UNAVAILABLE")
    distance = math.ceil(1.3 * metres(a, b))
    if c.mode == "transit":
        # Consented placeholder until TfL legs arrive: 10 min access/wait, 15 km/h.
        return RouteFact(
            distance_m=distance,
            duration_s=600 + math.ceil(distance / (15000 / 3600)),
            evidence="estimated",
            citations=["planning-policy:transit-10min-plus-15kmh; replace with TfL legs"],
        )
    return RouteFact(
        distance_m=distance,
        duration_s=math.ceil(distance / (4000 / 3600)),
        evidence="estimated",
        citations=["planning-policy:1.3-haversine-4kmh; may fail at barriers/closed paths"],
    )


def layout(
    day: Day,
    items: list[Item],
    c: TripConstraints,
    candidates: dict[uuid.UUID, Candidate],
    matrix: RouteMatrix,
) -> Day:
    lower, upper, _ = interval(day.date, c.window(day.date), c.timezone)
    transit_closed = c.mode == "transit" and (day.date.month, day.date.day) == (12, 25)
    cursor = lower
    previous = "start"
    origin, destination = c.origin(day.date), c.destination(day.date)
    point = (origin.latitude, origin.longitude) if origin else None
    placed: list[Item] = []
    legs: list[Leg] = []

    def connection(
        target: str,
        target_item: str,
        start: tuple[float, float],
        end: tuple[float, float],
        departure: datetime,
        source: str,
    ) -> Leg:
        if transit_closed:
            raise PlanningConflict("CHRISTMAS_TRANSIT_UNAVAILABLE")
        fact = route(source, target, start, end, c, matrix, departure)
        assert fact.duration_s is not None
        seconds = fact.scheduled_duration_s
        if seconds is None:
            seconds = math.ceil(fact.duration_s * 1.15) + (300 if fact.duration_s else 0)
        return Leg(
            from_id=source,
            to_id=target_item,
            start=departure,
            end=departure + timedelta(seconds=seconds),
            mode=c.mode,
            duration_s=seconds,
            distance_m=fact.distance_m,
            evidence=fact.evidence,
            citations=fact.citations,
            attribution=fact.attribution,
            segments=fact.segments,
            requested_at=fact.requested_at,
            step_free_requested=fact.step_free_requested,
        )

    if (
        c.first_day_origin
        and day.date == c.date_from
        and point
        and items
        and items[0].kind == "break"
    ):
        # Travel into London before a leading break so lunch can be taken near the first visit.
        first = next((item for item in items if item.place_id in candidates), None)
        if first is not None and first.place_id is not None:
            stop = candidates[first.place_id]
            coords = (stop.latitude, stop.longitude)
            transfer = connection(str(stop.id), str(first.id), point, coords, cursor, previous)
            legs.append(transfer)
            cursor, point, previous = transfer.end, coords, str(stop.id)

    for original in items:
        item = original.model_copy(deep=True)
        duration = item.end - item.start
        leg: Leg | None = None
        if item.kind == "break" and not item.locked:
            # Meal breaks float inside their window, right after the previous stop (live:
            # lunch fixed at 12:30 left 09:35-12:30 empty when a 3 h museum did not fit).
            meal = c.dinner_window if item.id == uuid.uuid5(day.id, "dinner") else c.meal_window
            if meal is not None:
                begin, end, _ = interval(day.date, meal, c.timezone)
                start = max(cursor, begin)
                if start + duration > end:
                    raise PlanningConflict("MEAL_WINDOW")
                item.start, item.end = start, start + duration
        candidate = candidates.get(item.place_id) if item.place_id else None
        if candidate:
            if point is not None and previous != str(candidate.id):
                leg = connection(
                    str(candidate.id),
                    str(item.id),
                    point,
                    (candidate.latitude, candidate.longitude),
                    cursor,
                    previous,
                )
                cursor = leg.end
            if candidate.closed_on(day.date) or candidate.visit_kind == "unavailable":
                raise PlanningConflict("CLOSED")
            outside = exterior_visit(candidate)
            windows, dated = (
                ([], False) if outside else opening_intervals(day.date, candidate.hours, c.timezone)
            )
            if c.require_checked_hours and not dated and not outside:
                raise PlanningConflict("HOURS_UNVERIFIED")
            if not outside and day.date in candidate.hours.dated and not windows:
                raise PlanningConflict("CLOSED")
            if (
                not outside
                and day.date not in candidate.hours.dated
                and (day.date.weekday() in candidate.hours.weekly and not windows)
            ):
                raise PlanningConflict("WEEKLY_CLOSED")
            if not item.locked and not item.fixed:
                start = cursor
                if windows:
                    fits = [
                        max(cursor, begin)
                        for begin, end, last in windows
                        if max(cursor, begin) + duration <= end
                        and max(cursor, begin) + timedelta(minutes=item.entry_buffer_minutes)
                        <= last
                    ]
                    if not fits:
                        raise PlanningConflict("OPENING_WINDOW")
                    start = min(fits)
                elif (
                    c.indoor_from
                    and not outside
                    and candidate.category not in EVENING_OUTDOOR
                    and candidate.category not in DUSK_CLOSING
                ):
                    # Unchecked indoor venues: wait for the usual opening time.
                    start = max(start, instant(day.date, c.indoor_from, c.timezone))
                item.start, item.end = start, start + duration
            if after_indoor_cutoff(item, candidate, windows, c, day.date):
                raise PlanningConflict("INDOOR_EVENING")
            if windows and not any(
                item.start >= begin
                and item.end <= end
                and item.start + timedelta(minutes=item.entry_buffer_minutes) <= last
                for begin, end, last in windows
            ):
                raise PlanningConflict("OPENING_WINDOW")
            point = candidate.latitude, candidate.longitude
            previous = str(candidate.id)
        if item.start < cursor or item.start < lower or item.end > upper:
            raise PlanningConflict("TIME_CONFLICT")
        if leg:
            legs.append(leg)
        placed.append(item)
        cursor = item.end
    if destination and point is not None and previous != "start":
        returning = connection(
            "end", "end", point, (destination.latitude, destination.longitude), cursor, previous
        )
        if returning.end > upper:
            raise PlanningConflict("RETURN_WINDOW")
        legs.append(returning)
    return Day(id=day.id, date=day.date, items=placed, legs=legs)


def connecting_walks(leg: Leg) -> list[int] | None:
    """Continuous provider-reported pedestrian segments for one connection."""
    if leg.mode == "walk":
        return None if leg.distance_m is None else [leg.distance_m]
    return segment_walks(leg.segments) if leg.mode == "transit" else None


def segment_walks(segments: list[JourneySegment]) -> list[int] | None:
    if not segments:
        return None
    runs: list[int] = []
    current = 0
    for segment in segments:
        if segment.mode in {"walk", "walking"}:
            if segment.distance_m is None:
                return None
            current += segment.distance_m
        elif segment.mode in {
            "bus",
            "public-bus",
            "tube",
            "overground",
            "elizabeth-line",
            "dlr",
            "tram",
            "river-bus",
            "river",
            "national-rail",
            "train",
            "coach",
            "cable-car",
        }:
            if current:
                runs.append(current)
                current = 0
        else:
            return None
    if current:
        runs.append(current)
    return runs


def _validate_proposal(snapshot: Snapshot, day_index: int, proposal: Day) -> ValidationReport:
    # Validation only reads the snapshot. Isolate the proposed day without deep-copying
    # the candidate catalogue and every other day on each insertion attempt.
    days = snapshot.days.copy()
    days[day_index] = proposal
    return validate(snapshot.model_copy(update={"days": days}), require_all=False)


def validate(snapshot: Snapshot, *, require_all: bool = True) -> ValidationReport:
    """Recalculate hard constraints from the final snapshot, independently of layout."""
    c = snapshot.constraints
    candidates = {v.id: v for v in snapshot.candidates}
    report = ValidationReport(status="validated", assumptions=list(ASSUMPTIONS))
    if c.indoor_until:
        report.assumptions.append(EVENING_ASSUMPTION.format(time=c.indoor_until.strftime("%H:%M")))
    if c.indoor_from:
        report.assumptions.append(MORNING_ASSUMPTION.format(time=c.indoor_from.strftime("%H:%M")))
    if c.indoor_until or c.indoor_from:
        report.assumptions.append(DUSK_ASSUMPTION)
    if c.closed_dates:
        dates = ", ".join(d.strftime("%d %b") for d in c.closed_dates)
        report.assumptions.append(CLOSED_ASSUMPTION.format(dates=dates))

    def hard(code: str, ids: list[str], text: str) -> None:
        report.hard_violations.append(Issue(code=code, item_ids=ids, details=text))

    def unknown(code: str, ids: list[str], text: str) -> None:
        report.unknowns.append(Issue(code=code, item_ids=ids, details=text))

    seen: set[uuid.UUID] = set()
    item_ids: set[uuid.UUID] = set()
    all_items: dict[uuid.UUID, Item] = {}
    if c.accessibility_required:
        unknown("ACCESSIBILITY_UNSUPPORTED", [], "Accessible venues and routing are unverified")
    if len(snapshot.days) != c.days or [d.date for d in snapshot.days] != [
        c.date_from + timedelta(days=i) for i in range(c.days)
    ]:
        hard("DATES", [], "Snapshot days must match the requested consecutive dates")
    total_cost = 0
    unknown_prices = 0
    for day in snapshot.days:
        origin, destination = c.origin(day.date), c.destination(day.date)
        totals = Totals()
        report.totals_by_day[str(day.date)] = totals
        lower, upper, _ = interval(day.date, c.window(day.date), c.timezone)
        timeline: list[tuple[datetime, datetime, str]] = []
        visits = 0
        breaks: list[Item] = []
        if day.items != sorted(day.items, key=lambda i: i.start):
            hard("ITEM_ORDER", [], "Items must be in chronological order")
        for item in day.items:
            key = [str(item.id)]
            if item.id in item_ids:
                hard("DUPLICATE_ITEM", key, "Item IDs must be unique")
            item_ids.add(item.id)
            if item.end <= item.start or item.start < lower or item.end > upper:
                hard("DAILY_WINDOW", key, "Item interval falls outside its local daily window")
            timeline.append((item.start, item.end, str(item.id)))
            no_admission = item.kind == "visit" and item.visit_kind in {"exterior", "event_venue"}
            if item.price_pence is None and no_admission:
                pass  # An exterior stop does not plan admission.
            elif item.price_pence is None:
                totals.unknown_cost_count += 1
                unknown("PRICE_UNKNOWN", key, "Null admission/meal price is not free")
            elif item.price_pence < 0:
                hard("NEGATIVE_PRICE", key, "Negative prices are invalid")
            elif item.price_evidence == "estimated":
                totals.estimated_cost_pence += item.price_pence
                unknown("PRICE_ESTIMATED", key, "Allowance/estimate is not a verified price")
            elif item.price_evidence in {"official_checked", "provider_reported"}:
                totals.known_cost_pence += item.price_pence
            else:
                hard("PRICE_EVIDENCE", key, "A price without evidence cannot be counted")
            if item.kind == "break":
                breaks.append(item)
                spans = [
                    interval(day.date, w, c.timezone)[:2]
                    for w in (c.meal_window, c.dinner_window)
                    if w
                ]
                if spans and (
                    not any(item.start >= b and item.end <= e for b, e in spans)
                    or item.end - item.start < timedelta(minutes=c.meal_minutes)
                ):
                    hard("MEAL_WINDOW", key, "Required meal duration must fit the meal window")
                continue
            visits += 1
            if item.place_id in seen:
                hard("DUPLICATE_VISIT", key, "A place cannot be visited twice")
            if item.place_id:
                seen.add(item.place_id)
                all_items[item.place_id] = item
            candidate = candidates.get(item.place_id) if item.place_id else None
            if not candidate:
                hard(
                    "MISSING_CANDIDATE", key, "Visit must reference a candidate in the fact bundle"
                )
                continue
            if candidate.id in c.excluded_place_ids or candidate.category in c.excluded_categories:
                hard("EXCLUDED", key, "Excluded place/category")
            if item.visit_kind != candidate.visit_kind:
                hard("VISIT_KIND", key, "Visit type must match the catalogue classification")
            if not item.fixed:
                expected_visit = visit(candidate, c, snapshot.trip_id)
                if (item.end - item.start) != (expected_visit.end - expected_visit.start) or (
                    item.entry_buffer_minutes != expected_visit.entry_buffer_minutes
                ):
                    hard("VISIT_DURATION", key, "Full visit duration and entry buffer are required")
            outside = exterior_visit(candidate)
            expected_price = (
                candidate.price_pence * c.adults
                if not outside and candidate.price_pence is not None
                else None
            )
            if item.price_pence != expected_price or item.price_evidence != (
                "unknown" if outside else candidate.price_evidence
            ):
                hard("ADMISSION_PRICE", key, "Admission must match the sourced per-adult amount")
            windows, dated = (
                ([], False) if outside else opening_intervals(day.date, candidate.hours, c.timezone)
            )
            if (
                candidate.closed_on(day.date)
                or candidate.visit_kind == "unavailable"
                or (not outside and day.date in candidate.hours.dated and not windows)
            ):
                hard("CLOSED", key, "Known closure overrides weekly/unknown access")
            elif not outside and day.date.weekday() in candidate.hours.weekly and not windows:
                hard("WEEKLY_CLOSED", key, "Reported weekly closure is excluded conservatively")
            elif windows and not any(
                item.start >= begin
                and item.end <= end
                and item.start + timedelta(minutes=item.entry_buffer_minutes) <= last
                for begin, end, last in windows
            ):
                hard("OPENING_WINDOW", key, "Whole visit and buffered entry must fit opening hours")
            if after_indoor_cutoff(item, candidate, windows, c, day.date):
                hard(
                    "INDOOR_EVENING", key, "Unchecked-hours indoor visits end by the evening cutoff"
                )
            if not dated and not outside:
                if c.require_checked_hours:
                    hard("HOURS_UNVERIFIED", key, "Date-specific hours are required")
                unknown("HOURS_UNKNOWN", key, "Date/holiday hours, closures and access unverified")
            if item.duration_evidence == "estimated":
                unknown("DURATION_ESTIMATED", key, "Category/pace duration, not venue guidance")
            totals.visit_s += int((item.end - item.start).total_seconds())
        for _, meal in c.meal_blocks(day.date):
            begin, end, _ = interval(day.date, meal, c.timezone)
            if sum(b.start >= begin and b.end <= end for b in breaks) != 1:
                hard("MEAL_REQUIRED", [], "Exactly one meal block is required per meal window")
        if visits > MAX_VISITS:
            hard("VISIT_CAP", [], f"At most {MAX_VISITS} visits/day")
        for leg in day.legs:
            if (
                leg.start < lower
                or leg.end > upper
                or leg.end < leg.start
                or int((leg.end - leg.start).total_seconds()) != leg.duration_s
            ):
                hard("LEG_TIME", [leg.from_id, leg.to_id], "Invalid travel interval or duration")
            if leg.mode != c.mode:
                hard("MODE", [], "Route mode differs from constraints")
            if leg.mode == "transit" and (day.date.month, day.date.day) == (12, 25):
                hard("CHRISTMAS_TRANSIT_UNAVAILABLE", [], "Ordinary London transit is unavailable")
            if (
                c.max_base_travel_minutes is not None
                and (
                    (leg.from_id == "start" and origin == c.start)
                    or (leg.to_id == "end" and destination == c.end)
                )
                and leg.duration_s > c.max_base_travel_minutes * 60
            ):
                hard(
                    "BASE_TRAVEL_CAP", [leg.to_id], "Connection to or from the base exceeds the cap"
                )
            timeline.append((leg.start, leg.end, leg.from_id + ":" + leg.to_id))
            totals.travel_s += leg.duration_s
            if leg.evidence == "estimated":
                unknown(
                    "ROUTE_ESTIMATED", [leg.to_id], "Heuristic may fail at barriers/closed paths"
                )
                if c.mode not in {"walk", "transit"} or not c.allow_estimated_walking:
                    hard("ROUTE_ESTIMATE_DENIED", [], "Estimated travel not permitted")
            walking = connecting_walks(leg)
            if walking is None and c.mode == "walk":
                hard("WALK_DISTANCE_UNKNOWN", [], "Walking ceiling needs distances")
            elif walking is None and c.mode == "transit":
                unknown(
                    "TRANSIT_WALKING_UNKNOWN", [leg.to_id], "Transit walking distance unavailable"
                )
            elif walking is not None:
                totals.walk_m += sum(walking)
                if any(distance > c.max_walk_m_leg for distance in walking):
                    hard("WALK_LEG_CAP", [leg.to_id], "Continuous walking leg exceeds cap")
            if c.mode != "walk":
                unknown("TRANSPORT_COST_UNKNOWN", [], "Fares/parking costs remain unknown")
                totals.unknown_cost_count += 1
        timeline.sort()
        for left, right in zip(timeline, timeline[1:], strict=False):
            if left[1] > right[0]:
                hard("OVERLAP", [left[2], right[2]], "Visits, meals and travel must not overlap")
        # Check travel continuity independently, including requested hotel departure/return.
        ordered_visits = [i for i in day.items if i.kind == "visit"]
        expected = []
        previous = "start" if origin else None
        for item in ordered_visits:
            if previous is not None:
                expected.append((previous, str(item.id)))
            previous = str(item.place_id)
        if destination and ordered_visits:
            expected.append((str(ordered_visits[-1].place_id), "end"))
        if [(leg.from_id, leg.to_id) for leg in day.legs] != expected:
            hard("LEG_CONTINUITY", [], "Missing, duplicated or mismatched connecting/return leg")
        by_item = {str(i.id): i for i in ordered_visits}
        by_place = {str(i.place_id): i for i in ordered_visits}
        for leg in day.legs:
            if leg.from_id in by_place and leg.start < by_place[leg.from_id].end:
                hard("LEG_DEPARTURE", [leg.from_id], "Travel must depart after its source visit")
            if leg.to_id in by_item and leg.end > by_item[leg.to_id].start:
                hard("LEG_ARRIVAL", [leg.to_id], "Travel must finish before its destination visit")
        if totals.walk_m > c.max_walk_m_day:
            hard("WALK_DAY_CAP", [], "Daily connecting walking exceeds cap")
        cost = totals.known_cost_pence + totals.estimated_cost_pence
        if c.day_budget_pence is not None and cost > c.day_budget_pence:
            hard("DAY_BUDGET", [], "Known costs plus explicit allowances exceed daily cap")
        total_cost += cost
        unknown_prices += totals.unknown_cost_count
    if c.budget_pence is not None and total_cost > c.budget_pence:
        hard("TRIP_BUDGET", [], "Known costs plus explicit allowances exceed total cap")
    if require_all:
        for pid in c.must_see_ids:
            if pid not in seen:
                hard("MUST_SEE_MISSING", [str(pid)], "Required place could not be scheduled")
        for appt in c.appointments:
            appointment_item = all_items.get(appt.place_id)
            if (
                not appointment_item
                or appointment_item.start != appt.start
                or (appointment_item.end != appt.end or not appointment_item.fixed)
            ):
                hard("APPOINTMENT", [str(appt.place_id)], "Fixed appointment must remain exact")
        if not seen:
            unknown("NO_VISITS", [], "No feasible supported visit; narrow the constraints")
    report.warnings.append("No accessibility or total physical-walking guarantee is provided.")
    if report.hard_violations:
        report.status = "infeasible"
    elif (
        c.accessibility_required
        or (
            c.require_verified_walking
            and any(v.code == "TRANSIT_WALKING_UNKNOWN" for v in report.unknowns)
        )
        or any(v.code == "NO_VISITS" for v in report.unknowns)
        or (
            c.require_verified_budget
            and (unknown_prices or any(v.code == "PRICE_ESTIMATED" for v in report.unknowns))
        )
    ):
        report.status = "needs_clarification"
    elif report.unknowns:
        report.status = "provisional"
    return report


def keep_sequence(
    snapshot: Snapshot,
    day_index: int,
    ordered: list[Candidate],
    used: set[uuid.UUID],
    c: TripConstraints,
    candidates: dict[uuid.UUID, Candidate],
    matrix: RouteMatrix,
) -> None:
    """Place a day's visits in the given order; each goes after the previous visit.

    Only the meal break may fall between them. A visit that no longer fits (e.g. a
    real leg is longer than its estimate) is left out; the rest keep their order. A
    must-see that does not fit in order may go anywhere in the day, and if it still does
    not fit, later non-must visits give way (live: real legs pushed the British Museum
    past closing and the re-plan dropped a must-see).
    """
    day = snapshot.days[day_index]

    def best_layout(items: list[Item], item: Item, positions: range) -> Day | None:
        best: tuple[tuple[int, int], Day] | None = None
        for position in positions:
            try:
                proposal = layout(
                    day, items[:position] + [item] + items[position:], c, candidates, matrix
                )
            except PlanningConflict:
                continue
            if _validate_proposal(snapshot, day_index, proposal).hard_violations:
                continue
            travel = sum(leg.duration_s for leg in proposal.legs)
            unchecked = sum(leg.evidence == "estimated" for leg in proposal.legs)
            score = unchecked, travel
            if best is None or score < best[0]:
                best = score, proposal
        return best[1] if best else None

    for candidate in ordered:
        if (
            candidate.id in used
            or candidate.id in c.excluded_place_ids
            or candidate.category in c.excluded_categories
            or candidate.hours.closed
        ):
            continue
        item = visit(candidate, c, snapshot.trip_id)
        last = max((k for k, i in enumerate(day.items) if i.kind == "visit"), default=-1)
        placed = best_layout(day.items, item, range(last + 1, len(day.items) + 1))
        if placed is None and candidate.id in c.must_see_ids:
            placed = best_layout(day.items, item, range(len(day.items) + 1))
            items = list(day.items)
            while placed is None:
                spare = [
                    k
                    for k, i in enumerate(items)
                    if i.kind == "visit" and not i.fixed and i.place_id not in c.must_see_ids
                ]
                if not spare:
                    break
                removed = items.pop(spare[-1])
                placed = best_layout(items, item, range(len(items) + 1))
                if placed is not None:
                    kept = {i.place_id for i in placed.items}
                    used.difference_update(
                        i.place_id for i in day.items if i.place_id and i.place_id not in kept
                    )
                del removed
        if placed is not None:
            day.items, day.legs = placed.items, placed.legs
            snapshot.days[day_index] = day
            used.add(candidate.id)


def generate(
    c: TripConstraints, values: list[Candidate], matrix: RouteMatrix | None = None
) -> Snapshot:
    if len(values) > MAX_PLAN_CANDIDATES or len({v.id for v in values}) != len(values):
        raise PlanningConflict("CANDIDATE_LIMIT_OR_DUPLICATE")
    candidates = {v.id: v for v in values}
    matrix = matrix or {}
    snapshot = Snapshot(
        constraints=c,
        days=[Day(date=c.date_from + timedelta(days=i)) for i in range(c.days)],
        candidates=values,
        report=ValidationReport(status="provisional"),
    )
    start_clock = time.monotonic()
    rejected: set[str] = set()
    used: set[uuid.UUID] = set()
    try:
        for day in snapshot.days:
            seeds: list[Item] = []
            blocks = c.meal_blocks(day.date)
            for label, meal_window in blocks:
                begin, end, _ = interval(day.date, meal_window, c.timezone)
                meal_end = begin + timedelta(minutes=c.meal_minutes)
                if meal_end > end:
                    raise PlanningConflict("MEAL_WINDOW")
                seeds.append(
                    Item(
                        id=uuid.uuid5(day.id, label),
                        kind="break",
                        name="Unbooked dinner break"
                        if label == "dinner"
                        else "Unbooked meal break",
                        start=begin,
                        end=meal_end,
                        duration_evidence="user_constraint",
                        fixed=True,
                        price_pence=c.meal_allowance_pence,
                        price_evidence="estimated"
                        if c.meal_allowance_pence is not None
                        else "unknown",
                    )
                )
            for appt in c.appointments:
                if appt.start.astimezone(ZoneInfo(c.timezone)).date() != day.date:
                    continue
                if appt.place_id not in candidates:
                    raise PlanningConflict("APPOINTMENT_CANDIDATE_MISSING")
                item = visit(candidates[appt.place_id], c, snapshot.trip_id)
                item.start, item.end = appt.start.astimezone(UTC), appt.end.astimezone(UTC)
                item.fixed, item.locked, item.entry_buffer_minutes = True, True, 0
                item.duration_evidence = "user_appointment"
                seeds.append(item)
                used.add(appt.place_id)
            fixed_visits = seeds[len(blocks) :]
            lower, upper, _ = interval(day.date, c.window(day.date), c.timezone)
            for meal, (_, meal_window) in zip(seeds, blocks, strict=False):
                meal_begin, meal_end, _ = interval(day.date, meal_window, c.timezone)
                options = sorted(
                    {max(meal_begin, lower)} | {max(meal_begin, i.end) for i in fixed_visits}
                )
                chosen = next(
                    (
                        start
                        for start in options
                        if (
                            start + timedelta(minutes=c.meal_minutes) <= min(meal_end, upper)
                            and all(
                                start >= i.end
                                or start + timedelta(minutes=c.meal_minutes) <= i.start
                                for i in fixed_visits
                            )
                        )
                    ),
                    None,
                )
                if chosen is None:
                    raise PlanningConflict("MEAL_WINDOW")
                meal.start, meal.end = chosen, chosen + timedelta(minutes=c.meal_minutes)
            seeds.sort(key=lambda i: i.start)
            placed = layout(day, seeds, c, candidates, matrix)
            day.items, day.legs = placed.items, placed.legs
        ordered = sorted(values, key=lambda v: (v.id not in c.must_see_ids, -v.score, str(v.id)))
        for day_index, day in enumerate(snapshot.days):
            evaluations = 0
            fixed_order = sorted(
                (v for v in values if v.day == day_index and v.order is not None),
                key=lambda v: v.order or 0,
            )
            if fixed_order:
                keep_sequence(snapshot, day_index, fixed_order, used, c, candidates, matrix)
                continue
            while sum(i.kind == "visit" for i in day.items) < MAX_VISITS:
                best: tuple[float, Day, uuid.UUID] | None = None
                for candidate in ordered:
                    if (
                        candidate.id in used
                        or candidate.id in c.excluded_place_ids
                        or candidate.category in c.excluded_categories
                        or candidate.hours.closed
                        or (candidate.day is not None and candidate.day != day_index)
                    ):
                        continue
                    item = visit(candidate, c, snapshot.trip_id)
                    for position in range(len(day.items) + 1):
                        if evaluations >= 200 or time.monotonic() - start_clock >= 4:
                            break
                        evaluations += 1
                        try:
                            proposal = layout(
                                day,
                                day.items[:position] + [item] + day.items[position:],
                                c,
                                candidates,
                                matrix,
                            )
                        except PlanningConflict as exc:
                            rejected.add(exc.code)
                            continue
                        report = _validate_proposal(snapshot, day_index, proposal)
                        if report.hard_violations:
                            rejected.update(v.code for v in report.hard_violations)
                            continue
                        travel = sum(leg.duration_s for leg in proposal.legs) - sum(
                            leg.duration_s for leg in day.legs
                        )
                        repeated = any(
                            i.place_id and candidates[i.place_id].category == candidate.category
                            for i in day.items
                        )
                        benefit = (
                            candidate.score
                            + (10 if candidate.id in c.must_see_ids else 0)
                            - travel / 6000
                            - (0.1 if repeated else 0)
                        )
                        if best is None or benefit > best[0]:
                            best = benefit, proposal, candidate.id
                    if evaluations >= 200 or time.monotonic() - start_clock >= 4:
                        break
                if best is None:
                    break
                day.items, day.legs = best[1].items, best[1].legs
                used.add(best[2])
            # Small deterministic local improvement: adjacent visits, preserving seeded slots.
            for index in range(len(day.items) - 1):
                if evaluations >= 200 or time.monotonic() - start_clock >= 4:
                    break
                a, b = day.items[index : index + 2]
                if a.fixed or a.locked or b.fixed or b.locked:
                    continue
                evaluations += 1
                sequence = list(day.items)
                sequence[index : index + 2] = [b, a]
                try:
                    proposal = layout(day, sequence, c, candidates, matrix)
                    report = _validate_proposal(snapshot, day_index, proposal)
                    if not report.hard_violations and sum(
                        leg.duration_s for leg in proposal.legs
                    ) < sum(leg.duration_s for leg in day.legs):
                        day.items, day.legs = proposal.items, proposal.legs
                except PlanningConflict:
                    pass
        snapshot.report = validate(snapshot)
        if rejected:
            snapshot.report.warnings.append("Rejected insertions: " + ", ".join(sorted(rejected)))
        if used != set(candidates):
            snapshot.report.warnings.append(
                "Some candidates were omitted to respect bounded search and hard constraints."
            )
    except TimeClarification as exc:
        snapshot.report = ValidationReport(
            status="needs_clarification",
            unknowns=[Issue(code="LOCAL_TIME_AMBIGUOUS", details=str(exc))],
            assumptions=list(ASSUMPTIONS),
        )
    except PlanningConflict as exc:
        snapshot.report = ValidationReport(
            status="infeasible",
            hard_violations=[Issue(code=exc.code, details="Fixed seeds conflict")],
        )
    return snapshot


def difference(before: Snapshot, after: Snapshot, revision: int, reason: str) -> TripDiff:
    old = {i.id: i for d in before.days for i in d.items}
    new = {i.id: i for d in after.days for i in d.items}
    common = old.keys() & new.keys()
    changed = []
    for iid in sorted(common, key=str):
        fields = [
            k for k in old[iid].model_dump() if old[iid].model_dump()[k] != new[iid].model_dump()[k]
        ]
        if fields:
            changed.append(ChangedItem(id=iid, fields=fields, before=old[iid], after=new[iid]))
    return TripDiff(
        base_revision=revision,
        added_item_ids=sorted(new.keys() - old.keys(), key=str),
        removed_item_ids=sorted(old.keys() - new.keys(), key=str),
        changed_items=changed,
        preserved_item_ids=sorted([i for i in common if old[i] == new[i]], key=str),
        reason=reason,
    )


def revise(
    before: Snapshot,
    request: EditRequest,
    replacement: Candidate | None = None,
    matrix: RouteMatrix | None = None,
) -> tuple[Snapshot, TripDiff]:
    after = before.model_copy(deep=True)
    day = next((d for d in after.days if d.id == request.day_id), None)
    if day is None:
        raise PlanningConflict("DAY_NOT_FOUND")
    target = next((i for i in day.items if i.id == request.item_id), None)
    if request.action != "reorder" and (not target or target.kind != "visit"):
        raise PlanningConflict("VISIT_NOT_FOUND")
    if target and (target.locked or target.fixed) and request.action != "lock":
        raise PlanningConflict("VISIT_LOCKED")
    if request.action == "lock":
        assert target
        target.locked = True
    else:
        items = list(day.items)
        targets = {str(item.id): str(item.place_id) for item in items if item.place_id}
        connections: RouteMatrix = {
            (leg.from_id, targets.get(leg.to_id, leg.to_id), day.date): RouteFact(
                duration_s=leg.duration_s,
                scheduled_duration_s=leg.duration_s,
                distance_m=leg.distance_m,
                evidence=leg.evidence,
                citations=leg.citations,
                attribution=leg.attribution,
                segments=leg.segments,
                requested_at=leg.requested_at,
                step_free_requested=bool(leg.step_free_requested),
            )
            for leg in day.legs
            if leg.citations
            and leg.evidence in {"provider_reported", "official_checked", "estimated"}
        }
        connections.update(matrix or {})
        if request.action == "replace":
            assert target and replacement
            if replacement.id in {i.place_id for d in after.days for i in d.items}:
                raise PlanningConflict("DUPLICATE_VISIT")
            index = items.index(target)
            item = visit(replacement, after.constraints, after.trip_id)
            duration = item.end - item.start
            item.start = target.start
            item.end = item.start + duration
            items[index] = item
            # All unrelated items retain exact normalized fields, including times.
            if replacement.id not in {v.id for v in after.candidates}:
                after.candidates = [v for v in after.candidates if v.id != target.place_id]
                after.candidates.append(replacement)
        elif request.action == "remove":
            assert target
            items.remove(target)
        elif request.action == "reorder":
            visits = {i.id: i for i in items if i.kind == "visit"}
            if len(request.ordered_item_ids) != len(visits) or set(request.ordered_item_ids) != set(
                visits
            ):
                raise PlanningConflict("ORDER_MUST_NAME_EVERY_VISIT_ONCE")
            ordered = iter(request.ordered_item_ids)
            items = [visits[next(ordered)] if i.kind == "visit" else i for i in items]
        candidates = {v.id: v for v in after.candidates}
        # Replace/remove preserve every unrelated time; reorder shifts only unlocked visits
        # on this day, retaining original lock flags after scheduling.
        flags = {i.id: i.locked for i in items}
        if request.action != "reorder":
            for item in items:
                item.locked = not (
                    request.action == "replace" and item.place_id == request.replacement_place_id
                )
        placed = layout(day, items, after.constraints, candidates, connections)
        for item in placed.items:
            item.locked = flags[item.id]
        day.items, day.legs = placed.items, placed.legs
    if request.action != "lock":
        date_label = day.date.isoformat()
        for entry in after.presentation:
            if entry.tool == "suggest_experiences":
                entry.data["ideas"] = [
                    row for row in entry.data.get("ideas", []) if row.get("date") != date_label
                ]
            elif entry.tool == "narrate_trip":
                entry.data["overview"] = ""
        kept_places = {
            str(item.place_id) for day in after.days for item in day.items if item.place_id
        }
        for entry in after.presentation:
            if entry.tool == "select_trip":
                entry.data["picks"] = [
                    row for row in entry.data.get("picks", []) if row.get("id") in kept_places
                ]
            elif entry.tool == "narrate_trip":
                entry.data["stops"] = [
                    row for row in entry.data.get("stops", []) if row.get("place_id") in kept_places
                ]
    after.report = validate(after)
    if after.report.status in {"infeasible", "needs_clarification"}:
        raise PlanningConflict("EDIT_CONSTRAINT_CONFLICT")
    if after.report.status == "provisional" and not request.accept_provisional:
        raise PlanningConflict("PROVISIONAL_ACCEPTANCE_REQUIRED")
    return after, difference(before, after, request.base_revision, request.reason)
