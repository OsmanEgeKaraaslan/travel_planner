"""Phase 5 bounded domain contracts. Public requests never accept provider facts/snapshots."""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from app.agent_contracts import JourneySegment, Point
from app.search_contracts import Citation, Contract
from app.visit_evidence import VisitKind

MAX_PLAN_CANDIDATES = 60

EvidenceState = Literal[
    "official_checked", "provider_reported", "estimated", "unknown", "conflicting"
]


class LocalWindow(Contract):
    start: time
    end: time
    last_entry: time | None = None

    @model_validator(mode="after")
    def naive_minutes(self) -> "LocalWindow":
        for value in (self.start, self.end, self.last_entry):
            if value and (value.tzinfo or value.second or value.microsecond):
                raise ValueError("Local minute precision required")
        if self.start == self.end:
            raise ValueError("Use explicit nonzero intervals; equal times do not mean 24/7")
        return self


class Hours(Contract):
    weekly: dict[int, list[LocalWindow]] = Field(default_factory=dict, max_length=7)
    dated: dict[date, list[LocalWindow]] = Field(default_factory=dict, max_length=8)
    evidence: EvidenceState = "unknown"
    citations: list[str] = Field(default_factory=list, max_length=10)
    attribution: list[str] = Field(default_factory=list, max_length=10)
    closed: bool = False

    @model_validator(mode="after")
    def supported(self) -> "Hours":
        if any(k not in range(7) or len(v) > 4 for k, v in self.weekly.items()):
            raise ValueError("Invalid weekly intervals")
        if any(len(v) > 4 for v in self.dated.values()):
            raise ValueError("Too many dated intervals")
        if (self.weekly or self.dated or self.closed) and (
            self.evidence not in {"official_checked", "provider_reported"} or not self.citations
        ):
            raise ValueError("Opening/closure assertions require evidence")
        return self


class Candidate(Point):
    id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(max_length=64)
    score: float = Field(default=1, ge=0, le=1, allow_inf_nan=False)
    citations: list[str] = Field(default_factory=list, max_length=10)
    sources: list[Citation] = Field(default_factory=list, max_length=10)
    hours: Hours = Field(default_factory=Hours)
    visit_kind: VisitKind | None = None
    closed_from: date | None = None
    reopened_on: date | None = None

    duration_minutes: int | None = Field(default=None, ge=10, le=480)
    duration_evidence: Literal["official_checked", "provider_reported", "estimated"] = "estimated"
    price_pence: int | None = Field(default=None, ge=0, le=1000000)
    price_evidence: EvidenceState = "unknown"
    # Day index the candidate is reserved for (area grouping); None = any day.
    day: int | None = Field(default=None, ge=0, le=4)
    # Visit position kept within that day (re-planning with fetched legs); None = free.
    order: int | None = Field(default=None, ge=0, le=29)

    def closed_on(self, day: date) -> bool:
        return self.hours.closed or (
            self.closed_from is not None
            and day >= self.closed_from
            and (self.reopened_on is None or day < self.reopened_on)
        )

    @model_validator(mode="after")
    def price_support(self) -> "Candidate":
        if self.price_pence is not None and (
            self.price_evidence not in {"official_checked", "provider_reported", "estimated"}
            or not self.citations
        ):
            raise ValueError("Prices need evidence; unknown is not free")
        return self


class Appointment(Contract):
    place_id: uuid.UUID
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def ordered(self) -> "Appointment":
        if not 600 <= (self.end - self.start).total_seconds() <= 28800:
            raise ValueError("Appointment must span 10–480 minutes")
        return self


class TripConstraints(Contract):
    destination_id: uuid.UUID
    timezone: Literal["Europe/London"] = "Europe/London"
    date_from: date
    days: int = Field(strict=True, default=1, ge=1, le=5)
    daily_window: LocalWindow = Field(
        default_factory=lambda: LocalWindow(start=time(9), end=time(18))
    )
    start: Point | None = None
    end: Point | None = None
    first_day_origin: Point | None = None
    last_day_destination: Point | None = None
    max_base_travel_minutes: int | None = Field(default=None, ge=10, le=180)
    mode: Literal["walk", "drive", "transit"] = "walk"
    allow_estimated_walking: StrictBool = False
    require_checked_hours: StrictBool = False
    require_verified_budget: StrictBool = False
    accessibility_required: StrictBool = False
    require_verified_walking: StrictBool | None = None
    max_walk_m_day: int = Field(strict=True, default=8000, ge=0, le=40000)
    max_walk_m_leg: int = Field(strict=True, default=2000, ge=0, le=10000)
    pace: Literal["slow", "normal", "fast"] = "normal"
    currency: Literal["GBP"] = "GBP"
    adults: int = Field(strict=True, default=1, ge=1, le=8)
    budget_pence: int | None = Field(strict=True, default=None, ge=0, le=10000000)
    day_budget_pence: int | None = Field(strict=True, default=None, ge=0, le=10000000)
    meal_window: LocalWindow | None = Field(
        default_factory=lambda: LocalWindow(start=time(12, 30), end=time(14))
    )
    # Optional evening meal block, planned only on days whose window covers it.
    dinner_window: LocalWindow | None = None
    meal_minutes: int = Field(strict=True, default=45, ge=15, le=120)
    meal_allowance_pence: int | None = Field(strict=True, default=None, ge=0, le=100000)
    excluded_place_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    excluded_categories: list[str] = Field(default_factory=list, max_length=15)
    must_see_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)
    appointments: list[Appointment] = Field(default_factory=list, max_length=10)
    # Arrival/departure: the first day starts no earlier, the last day ends no later.
    first_day_start: time | None = None
    last_day_end: time | None = None
    # A late arrival may run the first day past the daily window (an evening programme).
    first_day_end: time | None = None
    # Visits to places whose hours are unchecked end by this local time, except places
    # seen from outside (bridges, squares, monuments...). Most London museums and churches
    # close for visitors around 17:00-18:00. None = no evening rule.
    indoor_until: time | None = None
    # ...and start no earlier than this (most open at 10:00; live: an unchecked Tower of
    # London visit was planned at 07:55 for an early starter). None = no morning rule.
    indoor_from: time | None = None
    # Dates when indoor venues without date-specific hours are treated as closed
    # (Christmas, Boxing Day, New Year's Day in London).
    closed_dates: list[date] = Field(default_factory=list, max_length=5)

    def origin(self, day: date) -> Point | None:
        return (
            self.first_day_origin if day == self.date_from and self.first_day_origin else self.start
        )

    def destination(self, day: date) -> Point | None:
        last = day == self.date_from + timedelta(days=self.days - 1)
        return self.last_day_destination if last and self.last_day_destination else self.end

    def window(self, day: date) -> LocalWindow:
        """The daily window narrowed on the first and last trip day."""
        start, end = self.daily_window.start, self.daily_window.end
        if self.first_day_start and day == self.date_from:
            # An early start ("I start at 7am") may open the first day before the usual
            # window; a late arrival narrows it.
            start = self.first_day_start
            if self.first_day_end:
                end = max(end, self.first_day_end)
        if self.last_day_end and day == self.date_from + timedelta(days=self.days - 1):
            end = min(end, self.last_day_end)
        if start >= end:
            raise ValueError("Arrival/departure leaves no sightseeing time that day")
        return LocalWindow(start=start, end=end)

    def meal_blocks(self, day: date) -> list[tuple[str, LocalWindow]]:
        """Meal blocks ("meal" = lunch, "dinner") whose window the day's window covers."""
        window = self.window(day)
        blocks = []
        for label, meal in (("meal", self.meal_window), ("dinner", self.dinner_window)):
            if not meal:
                continue
            begin = max(window.start, meal.start)
            end = min(window.end, meal.end)
            minutes = (end.hour * 60 + end.minute) - (begin.hour * 60 + begin.minute)
            if minutes >= self.meal_minutes:
                blocks.append((label, meal))
        return blocks

    def meal_on(self, day: date) -> bool:
        """A lunch block is planned only when the day's window covers the meal window."""
        return any(label == "meal" for label, _ in self.meal_blocks(day))

    @model_validator(mode="after")
    def consistent(self) -> "TripConstraints":
        if not date(2000, 1, 1) <= self.date_from <= date(2100, 12, 27):
            raise ValueError("Supported trip dates are 2000 through 2100")
        if self.daily_window.start >= self.daily_window.end:
            raise ValueError("Daily window must be within one local day")
        for value in (
            self.first_day_start,
            self.last_day_end,
            self.first_day_end,
            self.indoor_until,
            self.indoor_from,
        ):
            if value and (value.tzinfo or value.second or value.microsecond):
                raise ValueError("Local minute precision required")
        if self.first_day_end and not self.first_day_start:
            raise ValueError("A first-day end needs an arrival time")
        self.window(self.date_from)
        self.window(self.date_from + timedelta(days=self.days - 1))
        if self.meal_window and self.meal_window.start >= self.meal_window.end:
            raise ValueError("Meal window must be within one local day")
        if self.dinner_window and (
            self.dinner_window.start >= self.dinner_window.end
            or (self.meal_window and self.dinner_window.start < self.meal_window.end)
        ):
            raise ValueError("Dinner window must follow the meal window within one local day")
        if len({a.place_id for a in self.appointments}) != len(self.appointments):
            raise ValueError("Duplicate appointments")
        return self


class RouteFact(Contract):
    duration_s: int | None = Field(default=None, ge=0, le=86400)
    scheduled_duration_s: int | None = Field(default=None, ge=0, le=86400)
    distance_m: int | None = Field(default=None, ge=0, le=1000000)
    unreachable: bool = False
    evidence: EvidenceState = "unknown"
    citations: list[str] = Field(default_factory=list, max_length=10)
    attribution: list[str] = Field(default_factory=list, max_length=10)
    segments: list[JourneySegment] = Field(default_factory=list, max_length=24)
    requested_at: AwareDatetime | None = None
    step_free_requested: StrictBool = False

    @model_validator(mode="after")
    def supported(self) -> "RouteFact":
        if (self.duration_s is not None or self.distance_m is not None or self.unreachable) and (
            self.evidence not in {"official_checked", "provider_reported", "estimated"}
            or not self.citations
        ):
            raise ValueError("Route facts need provenance")
        return self


class Item(Contract):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    kind: Literal["visit", "break"]
    place_id: uuid.UUID | None = None
    name: str
    visit_kind: VisitKind | None = None
    start: AwareDatetime
    end: AwareDatetime
    duration_evidence: str
    entry_buffer_minutes: int = 0
    locked: bool = False
    fixed: bool = False
    price_pence: int | None = None
    price_evidence: EvidenceState = "unknown"
    citations: list[str] = Field(default_factory=list)
    sources: list[Citation] = Field(default_factory=list)


class Leg(Contract):
    from_id: str
    to_id: str
    start: AwareDatetime
    end: AwareDatetime
    mode: Literal["walk", "drive", "transit"]
    duration_s: int
    distance_m: int | None
    evidence: EvidenceState
    citations: list[str]
    attribution: list[str] = Field(default_factory=list)
    geometry: None = None
    segments: list[JourneySegment] = Field(default_factory=list, max_length=24)
    requested_at: AwareDatetime | None = None
    step_free_requested: StrictBool | None = None


class Day(Contract):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    date: date
    items: list[Item] = Field(default_factory=list)
    legs: list[Leg] = Field(default_factory=list)


class Issue(Contract):
    code: str
    item_ids: list[str] = Field(default_factory=list)
    details: str


class Totals(Contract):
    walk_m: int = 0
    travel_s: int = 0
    visit_s: int = 0
    known_cost_pence: int = 0
    estimated_cost_pence: int = 0
    unknown_cost_count: int = 0


class ValidationReport(Contract):
    status: Literal["validated", "provisional", "infeasible", "needs_clarification"]
    hard_violations: list[Issue] = Field(default_factory=list)
    unknowns: list[Issue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    totals_by_day: dict[str, Totals] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    input_version: str = "phase5-v1"


class PresentationEntry(Contract):
    tool: Literal["understand_trip", "select_trip", "narrate_trip", "suggest_experiences"]
    data: dict[str, Any]


class Snapshot(Contract):
    schema_version: Literal["phase5-v1"] = "phase5-v1"
    trip_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    constraints: TripConstraints
    days: list[Day]
    candidates: list[Candidate] = Field(max_length=MAX_PLAN_CANDIDATES)
    report: ValidationReport
    presentation: list[PresentationEntry] = Field(default_factory=list, max_length=4)


class GenerateRequest(Contract):
    constraints: TripConstraints
    query: str = Field(default="cultural history", min_length=1, max_length=240)
    candidate_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PLAN_CANDIDATES)
    # Optional area grouping: day_groups[i] lists candidates reserved for day i.
    day_groups: list[list[uuid.UUID]] = Field(default_factory=list, max_length=5)
    # Estimated visit minutes for this plan (e.g. an exterior-only photo stop); clamped
    # by category in the planner and always labelled as estimates.
    visit_minutes: dict[uuid.UUID, int] = Field(
        default_factory=dict, max_length=MAX_PLAN_CANDIDATES
    )
    # Keep each day group's listed order. Fetched transit legs are directional pairs;
    # re-ordering after they arrive left most of them unused (live: 0.22 coverage).
    keep_order: bool = False

    @model_validator(mode="after")
    def groups_fit(self) -> "GenerateRequest":
        grouped = [i for group in self.day_groups for i in group]
        if len(self.day_groups) > self.constraints.days:
            raise ValueError("More day groups than trip days")
        if len(grouped) != len(set(grouped)):
            raise ValueError("Each candidate belongs to at most one day group")
        if len(grouped) > MAX_PLAN_CANDIDATES:
            raise ValueError(f"Day groups may contain at most {MAX_PLAN_CANDIDATES} candidates")
        if self.candidate_ids and not set(grouped) <= set(self.candidate_ids):
            raise ValueError("Day groups may only use requested candidates")
        if self.candidate_ids and not set(self.visit_minutes) <= set(self.candidate_ids):
            raise ValueError("Visit minutes may only cover requested candidates")
        if any(not 5 <= v <= 480 for v in self.visit_minutes.values()):
            raise ValueError("Visit minutes must be between 5 and 480")
        if self.keep_order and not self.day_groups:
            raise ValueError("Keeping order needs day groups")
        return self


class EditRequest(Contract):
    base_revision: int = Field(strict=True, ge=1)
    action: Literal["replace", "reorder", "remove", "lock"]
    day_id: uuid.UUID
    item_id: uuid.UUID | None = None
    replacement_place_id: uuid.UUID | None = None
    ordered_item_ids: list[uuid.UUID] = Field(default_factory=list, max_length=6)
    reason: str = Field(default="User requested a narrow edit", min_length=1, max_length=240)
    accept_provisional: StrictBool = False

    @model_validator(mode="after")
    def targets(self) -> "EditRequest":
        if self.action != "reorder" and self.item_id is None:
            raise ValueError("Stable target item ID required")
        if self.action == "replace" and self.replacement_place_id is None:
            raise ValueError("Replacement required")
        if self.action == "reorder" and not self.ordered_item_ids:
            raise ValueError("Explicit order required")
        return self


class PlanCommand(Contract):
    action: Literal["create", "edit"] = "create"
    create: GenerateRequest | None = None
    itinerary_id: uuid.UUID | None = None
    edit: EditRequest | None = None

    @model_validator(mode="after")
    def operation(self) -> "PlanCommand":
        if self.action == "create":
            if self.create is None or self.itinerary_id or self.edit:
                raise ValueError("Create requires only create request")
        elif not self.itinerary_id or not self.edit or self.create:
            raise ValueError("Edit requires itinerary and edit request")
        return self


class SaveRequest(Contract):
    proposal_id: uuid.UUID
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    accept_provisional: StrictBool = False


class LoadRequest(Contract):
    itinerary_id: uuid.UUID
    revision: int | None = Field(strict=True, default=None, ge=1)
    day: int = Field(strict=True, default=1, ge=1, le=5)


class ChangedItem(Contract):
    id: uuid.UUID
    fields: list[str]
    before: Item
    after: Item


class TripDiff(Contract):
    base_revision: int
    added_item_ids: list[uuid.UUID]
    removed_item_ids: list[uuid.UUID]
    changed_items: list[ChangedItem]
    preserved_item_ids: list[uuid.UUID]
    reason: str


class ProposalView(Contract):
    id: uuid.UUID
    snapshot: Snapshot
    expires_at: datetime


class ItineraryView(Contract):
    id: uuid.UUID
    revision: int
    snapshot: Snapshot
    diff: TripDiff | None = None
