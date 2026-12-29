"""Independent schedule oracle, 30 named boundary fixtures and randomized properties."""

import random
import time as clock
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from planning_fixtures import DAY, SOURCE, candidate, constraints, matrix
from pydantic import ValidationError

from app.planning import PlanningConflict, generate, revise, validate
from app.planning_contracts import (
    Appointment,
    EditRequest,
    GenerateRequest,
    Hours,
    LocalWindow,
    Point,
    RouteFact,
)
from app.planning_time import TimeClarification, instant, opening_intervals


def independent_oracle(plan):
    """Checks raw instants, arithmetic and boundaries without calling production validation."""
    c = plan.constraints
    seen = set()
    total_cost = 0
    for day in plan.days:
        events = [(i.start, i.end) for i in day.items] + [(leg.start, leg.end) for leg in day.legs]
        events.sort()
        assert all(a <= b for a, b in events)
        assert all(a[1] <= b[0] for a, b in zip(events, events[1:], strict=False))
        tz = ZoneInfo(c.timezone)
        for start, end in events:
            assert start.astimezone(tz).date() == day.date
            assert start.astimezone(tz).time() >= c.daily_window.start
            assert end.astimezone(tz).date() == day.date
            assert end.astimezone(tz).time() <= c.daily_window.end
        visits = [i for i in day.items if i.kind == "visit"]
        assert len(visits) <= 6
        for item in visits:
            assert item.place_id not in seen
            assert item.place_id not in c.excluded_place_ids
            seen.add(item.place_id)
            fact = next(v for v in plan.candidates if v.id == item.place_id)
            assert fact.category not in c.excluded_categories
            assert not fact.hours.closed
            if day.date in fact.hours.dated:
                allowed = False
                for window in fact.hours.dated[day.date]:
                    opening = datetime.combine(day.date, window.start, tzinfo=tz).astimezone(UTC)
                    closing_day = day.date + timedelta(days=window.end < window.start)
                    closing = datetime.combine(closing_day, window.end, tzinfo=tz).astimezone(UTC)
                    last_day = day.date + timedelta(
                        days=(window.last_entry is not None and window.last_entry < window.start)
                    )
                    last = (
                        datetime.combine(last_day, window.last_entry, tzinfo=tz).astimezone(UTC)
                        if window.last_entry
                        else closing
                    )
                    allowed |= (
                        opening <= item.start
                        and item.end <= closing
                        and (item.start + timedelta(minutes=item.entry_buffer_minutes) <= last)
                    )
                assert allowed
        meals = [i for i in day.items if i.kind == "break"]
        if c.meal_window:
            assert len(meals) == 1
            assert meals[0].start.astimezone(tz).time() >= c.meal_window.start
            assert meals[0].end.astimezone(tz).time() <= c.meal_window.end
        walk = sum(leg.distance_m or 0 for leg in day.legs if leg.mode == "walk")
        assert walk <= c.max_walk_m_day
        assert all(
            (leg.distance_m or 0) <= c.max_walk_m_leg for leg in day.legs if leg.mode == "walk"
        )
        assert all((leg.end - leg.start).total_seconds() == leg.duration_s for leg in day.legs)
        cost = sum(i.price_pence or 0 for i in day.items)
        if c.day_budget_pence is not None:
            assert cost <= c.day_budget_pence
        total_cost += cost
    if c.budget_pence is not None:
        assert total_cost <= c.budget_pence
    return seen


CASES = [
    "single_verified",
    "two_verified",
    "three_verified",
    "five_days",
    "unknown_hours",
    "weekly_holiday_unverified",
    "dated_holiday_closed",
    "permanent_closure",
    "late_opening_wait",
    "last_entry_reject",
    "whole_visit_must_fit",
    "unknown_price",
    "zero_price_supported",
    "global_budget",
    "day_budget",
    "adult_multiplier",
    "walking_day_cap",
    "walking_leg_cap",
    "unreachable",
    "asymmetric_routes",
    "estimated_walk",
    "drive_no_fallback",
    "strict_hours",
    "strict_budget",
    "meal_window",
    "fixed_appointment",
    "excluded_category",
    "excluded_id",
    "must_see_conflict",
    "hotel_return",
]


@pytest.mark.parametrize("case", CASES)
def test_thirty_independent_boundary_fixtures(case):
    values = [candidate(1), candidate(2), candidate(3)]
    c = constraints()
    routes = matrix(values)
    expected_min, expected_max = 1, 3
    expected_status = "validated"
    if case == "single_verified":
        values = values[:1]
        expected_min = expected_max = 1
    elif case == "two_verified":
        values = values[:2]
        expected_min = expected_max = 2
    elif case == "three_verified":
        expected_min = expected_max = 3
    elif case == "five_days":
        c.days = 5
        values = [candidate(i) for i in range(1, 16)]
        routes = matrix(values)
        expected_min = expected_max = 15
    elif case in {"unknown_hours", "weekly_holiday_unverified"}:
        for v in values:
            v.hours = (
                Hours()
                if case == "unknown_hours"
                else Hours(
                    weekly={DAY.weekday(): [LocalWindow(start=time(9), end=time(18))]},
                    evidence="provider_reported",
                    citations=[SOURCE],
                )
            )
        expected_status = "provisional"
    elif case in {"dated_holiday_closed", "permanent_closure"}:
        values[0].hours = Hours(
            dated={DAY: []},
            closed=case == "permanent_closure",
            evidence="official_checked",
            citations=[SOURCE],
        )
        expected_min = expected_max = 2
    elif case == "late_opening_wait":
        values = [
            candidate(
                1,
                hours=Hours(
                    dated={DAY: [LocalWindow(start=time(13), end=time(17))]},
                    evidence="official_checked",
                    citations=[SOURCE],
                ),
            )
        ]
    elif case in {"last_entry_reject", "whole_visit_must_fit"}:
        values[0].duration_minutes = 90
        values[0].hours = Hours(
            dated={
                DAY: [
                    LocalWindow(
                        start=time(15),
                        end=time(16),
                        last_entry=time(15) if case == "last_entry_reject" else None,
                    )
                ]
            },
            evidence="official_checked",
            citations=[SOURCE],
        )
        expected_min = expected_max = 2
    elif case == "unknown_price":
        values[0].price_pence, values[0].price_evidence = None, "unknown"
        expected_status = "provisional"
    elif case == "zero_price_supported":
        values[0].price_pence = 0
    elif case in {"global_budget", "day_budget"}:
        if case == "global_budget":
            c.budget_pence, c.days = 2000, 2
        else:
            c.day_budget_pence = 2000
        expected_min = expected_max = 2
    elif case == "adult_multiplier":
        c.adults, c.budget_pence = 2, 2000
        expected_min = expected_max = 1
    elif case in {"walking_day_cap", "walking_leg_cap"}:
        if case == "walking_day_cap":
            c.max_walk_m_day = 200
        else:
            c.max_walk_m_leg = 100
            expected_min = expected_max = 1
        expected_max = min(expected_max, 2 if case == "walking_day_cap" else 1)
    elif case == "unreachable":
        routes = {
            k: RouteFact(unreachable=True, evidence="provider_reported", citations=[SOURCE])
            for k in routes
        }
        expected_min = expected_max = 1
    elif case == "asymmetric_routes":
        routes[(str(values[0].id), str(values[1].id))] = RouteFact(
            duration_s=10000, distance_m=200, evidence="provider_reported", citations=[SOURCE]
        )
    elif case == "estimated_walk":
        routes = {}
        expected_status = "provisional"
    elif case == "drive_no_fallback":
        c.mode, routes = "drive", {}
        expected_min = expected_max = 1
    elif case == "strict_hours":
        values[0].hours = Hours()
        c.require_checked_hours = True
        expected_min = expected_max = 2
    elif case == "strict_budget":
        c.require_verified_budget, c.budget_pence = True, 5000
        values[0].price_pence, values[0].price_evidence = None, "unknown"
        expected_status = "needs_clarification"
    elif case == "meal_window":
        c.meal_window = LocalWindow(start=time(12), end=time(14))
        c.meal_allowance_pence = 1500
        expected_status = "provisional"
    elif case == "fixed_appointment":
        c.appointments = [
            Appointment(
                place_id=values[0].id, start=instant(DAY, time(10)), end=instant(DAY, time(11))
            )
        ]
    elif case == "excluded_category":
        c.excluded_categories = ["museum"]
        expected_min = expected_max = 0
        expected_status = "needs_clarification"
    elif case == "excluded_id":
        c.excluded_place_ids = [values[0].id]
        expected_min = expected_max = 2
    elif case == "must_see_conflict":
        c.must_see_ids, c.excluded_place_ids = [values[0].id], [values[0].id]
        expected_status = "infeasible"
    elif case == "hotel_return":
        c.start = c.end = Point(latitude=51.5, longitude=-0.1)
        for v in values:
            for k in [("start", str(v.id)), (str(v.id), "end")]:
                routes[k] = RouteFact(
                    duration_s=300, distance_m=200, evidence="provider_reported", citations=[SOURCE]
                )
    plan = generate(c, values, routes)
    assert plan.report.status == expected_status, plan.report
    if expected_status != "infeasible":
        seen = independent_oracle(plan)
        assert expected_min <= len(seen) <= expected_max
        assert not plan.report.hard_violations
    if case in {
        "dated_holiday_closed",
        "permanent_closure",
        "strict_hours",
        "last_entry_reject",
        "whole_visit_must_fit",
    }:
        assert values[0].id not in {i.place_id for d in plan.days for i in d.items}
    if case == "late_opening_wait":
        assert plan.days[0].items[0].start == instant(DAY, time(13))
    if case == "asymmetric_routes":
        sequence = [i.place_id for i in plan.days[0].items]
        assert sequence.index(values[1].id) < sequence.index(values[0].id)
    if case == "hotel_return":
        assert plan.days[0].legs[0].from_id == "start"
        assert plan.days[0].legs[-1].to_id == "end"
    if case == "meal_window":
        meals = [i for i in plan.days[0].items if i.kind == "break"]
        assert len(meals) == 1
        assert (meals[0].end - meals[0].start).total_seconds() == c.meal_minutes * 60


@pytest.mark.parametrize("seed", range(60))
def test_randomized_no_overlap_budget_distance_and_duplicate_properties(seed):
    rng = random.Random(seed)
    c = constraints(
        days=rng.randint(1, 5),
        budget_pence=rng.randint(1000, 18000),
        max_walk_m_day=rng.randint(200, 5000),
    )
    values = [
        candidate(
            i,
            latitude=51.5 + rng.uniform(-0.01, 0.01),
            duration_minutes=rng.randint(20, 180),
            price_pence=rng.randint(0, 3000),
        )
        for i in range(1, rng.randint(5, 20))
    ]
    plan = generate(c, values)
    assert not plan.report.hard_violations
    independent_oracle(plan)


@pytest.mark.parametrize("day", [date(2027, 3, 28), date(2027, 10, 31)])
def test_dst_ambiguous_and_nonexistent_times_need_clarification(day):
    with pytest.raises(TimeClarification):
        instant(day, time(1, 30))
    c = constraints()
    c.date_from, c.daily_window = day, LocalWindow(start=time(1, 30), end=time(6))
    assert generate(c, []).report.status == "needs_clarification"


def test_overnight_split_last_entry_and_dated_closure_override():
    yesterday = DAY - timedelta(days=1)
    hours = Hours(
        dated={yesterday: [LocalWindow(start=time(22), end=time(2), last_entry=time(1))]},
        evidence="official_checked",
        citations=[SOURCE],
    )
    windows, dated = opening_intervals(DAY, hours, "Europe/London")
    assert not dated
    assert windows[0][0] == instant(yesterday, time(22))
    assert windows[0][1] == instant(DAY, time(2))
    assert windows[0][2] == instant(DAY, time(1))
    hours.dated[DAY] = []
    assert opening_intervals(DAY, hours, "Europe/London") == ([], True)


def test_narrow_replace_preserves_unrelated_fields_days_and_locks():
    values = [candidate(i) for i in range(1, 9)]
    c = constraints(days=2)
    before = generate(c, values, matrix(values))
    target = before.days[0].items[0]
    replacement = candidate(99)
    routes = matrix(values + [replacement])
    request = EditRequest(
        base_revision=1,
        action="replace",
        day_id=before.days[0].id,
        item_id=target.id,
        replacement_place_id=replacement.id,
        accept_provisional=True,
    )
    after, diff = revise(before, request, replacement, routes)
    assert after.days[1].model_dump(mode="json") == before.days[1].model_dump(mode="json")
    old = {i.id: i for i in before.days[0].items if i.id != target.id}
    new = {i.id: i for i in after.days[0].items if i.id in old}
    assert old == new
    assert diff.removed_item_ids == [target.id]
    assert len(diff.added_item_ids) == 1
    independent_oracle(after)
    target.locked = True
    with pytest.raises(PlanningConflict, match="VISIT_LOCKED"):
        revise(before, request, replacement, routes)


def test_failed_replacement_preserves_original_and_global_budget():
    values = [candidate(1), candidate(2)]
    c = constraints(budget_pence=2000)
    before = generate(c, values, matrix(values))
    original = before.model_dump(mode="json")
    target = before.days[0].items[0]
    replacement = candidate(99, duration_minutes=480, price_pence=10000)
    request = EditRequest(
        base_revision=1,
        action="replace",
        day_id=before.days[0].id,
        item_id=target.id,
        replacement_place_id=replacement.id,
        accept_provisional=True,
    )
    with pytest.raises(PlanningConflict):
        revise(before, request, replacement, matrix(values + [replacement]))
    assert before.model_dump(mode="json") == original


def test_reorder_preserves_other_day_and_all_visit_ids():
    values = [candidate(i) for i in range(1, 9)]
    before = generate(constraints(days=2), values, matrix(values))
    day = before.days[0]
    order = [i.id for i in reversed(day.items)]
    after, diff = revise(
        before,
        EditRequest(
            base_revision=1,
            action="reorder",
            day_id=day.id,
            ordered_item_ids=order,
            accept_provisional=True,
        ),
        matrix=matrix(values),
    )
    assert [i.id for i in after.days[0].items] == order
    assert after.days[1] == before.days[1]
    assert not diff.added_item_ids and not diff.removed_item_ids
    independent_oracle(after)


def test_independent_validator_rejects_tampering():
    values = [candidate(1), candidate(2)]
    plan = generate(constraints(), values, matrix(values))
    plan.days[0].items[1].start = plan.days[0].items[0].start
    assert "OVERLAP" in {v.code for v in validate(plan).hard_violations}
    plan = generate(constraints(), values, matrix(values))
    plan.days[0].legs.clear()
    assert "LEG_CONTINUITY" in {v.code for v in validate(plan).hard_violations}


def test_planner_bounded_sixty_candidates_five_days():
    values = [candidate(i, duration_minutes=30) for i in range(1, 61)]
    ids = [item.id for item in values]
    request = GenerateRequest(
        constraints=constraints(days=5),
        candidate_ids=ids,
        day_groups=[ids[i : i + 12] for i in range(0, 60, 12)],
        visit_minutes=dict.fromkeys(ids, 30),
    )
    start = clock.monotonic()
    plan = generate(request.constraints, values, matrix(values))
    elapsed = clock.monotonic() - start
    assert elapsed < 5
    assert len(plan.candidates) == 60
    assert len(independent_oracle(plan)) > 5
    with pytest.raises(ValidationError, match="candidate_ids"):
        GenerateRequest(constraints=request.constraints, candidate_ids=[*ids, uuid.UUID(int=61)])
    with pytest.raises(PlanningConflict, match="CANDIDATE_LIMIT_OR_DUPLICATE"):
        generate(request.constraints, [*values, candidate(61)])


def test_contracts_reject_unbounded_or_unproven_inputs():
    with pytest.raises(ValidationError):
        constraints(days=6)
    with pytest.raises(ValidationError):
        candidate(price_pence=0, price_evidence="unknown")
    with pytest.raises(ValidationError):
        Hours(closed=True)
    with pytest.raises(PlanningConflict):
        generate(constraints(), [candidate(1)] * 31)


def test_arrival_and_departure_narrow_first_and_last_day():
    c = constraints(days=2, first_day_start=time(14), last_day_end=time(12))
    plan = generate(c, [candidate(n) for n in range(1, 7)], {})
    first, last = plan.days
    london = ZoneInfo("Europe/London")
    assert all(i.start.astimezone(london).time() >= time(14) for i in first.items)
    assert all(i.end.astimezone(london).time() <= time(12) for i in last.items)
    # The arrival afternoon misses the 12:30-14:00 meal window, so no meal is forced.
    assert not any(i.kind == "break" for i in first.items)
    assert not plan.report.hard_violations
    assert first.date == DAY


def test_arrival_after_sightseeing_hours_is_rejected_not_widened():
    with pytest.raises(ValidationError):
        constraints(days=1, first_day_start=time(19))


def test_day_reserved_candidates_are_only_scheduled_on_their_day():
    first = candidate(1).model_copy(update={"day": 1})
    second = candidate(2).model_copy(update={"day": 0})
    plan = generate(constraints(days=2), [first, second], {})
    by_day = [{i.place_id for i in d.items if i.kind == "visit"} for d in plan.days]
    assert first.id in by_day[1] and first.id not in by_day[0]
    assert second.id in by_day[0]


def test_day_groups_must_fit_trip_and_candidates():
    from app.planning_contracts import GenerateRequest

    ids = [candidate(n).id for n in (1, 2)]
    base = {"constraints": constraints(days=1).model_dump(mode="json"), "candidate_ids": ids}
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({**base, "day_groups": [[ids[0]], [ids[1]]]})
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({**base, "day_groups": [[candidate(9).id]]})
    assert GenerateRequest.model_validate({**base, "day_groups": [ids]}).day_groups == [ids]


def test_exterior_categories_get_short_default_visits_and_estimates_are_bounded():
    from app.planning import bounded_minutes

    bridge = candidate(1).model_copy(update={"category": "bridge", "duration_minutes": None})
    plan = generate(constraints(days=1), [bridge], {})
    item = next(i for d in plan.days for i in d.items if i.kind == "visit")
    assert (item.end - item.start).total_seconds() / 60 == 20 + item.entry_buffer_minutes
    assert bounded_minutes("bridge", 200) == 40  # a bridge is never a three-hour visit
    assert bounded_minutes("museum", 5) == 45
    assert bounded_minutes("unknown", 500) == 180


def test_visit_minutes_must_cover_requested_candidates_only():
    from app.planning_contracts import GenerateRequest

    ids = [candidate(n).id for n in (1, 2)]
    base = {"constraints": constraints(days=1).model_dump(mode="json"), "candidate_ids": ids}
    assert GenerateRequest.model_validate({**base, "visit_minutes": {str(ids[0]): 20}})
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({**base, "visit_minutes": {str(candidate(9).id): 20}})
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({**base, "visit_minutes": {str(ids[0]): 900}})


def test_fixed_order_keeps_fetched_legs_in_use():
    # Reverse pairs are much faster, so a free planner would re-order the day and lose
    # the legs fetched for the given direction.
    values = [candidate(n).model_copy(update={"day": 0, "order": n - 1}) for n in (1, 2, 3)]
    legs = matrix(values)
    for a, b in [(1, 2), (2, 3)]:
        legs[str(uuid.UUID(int=a)), str(uuid.UUID(int=b))] = legs[
            str(uuid.UUID(int=a)), str(uuid.UUID(int=b))
        ].model_copy(update={"duration_s": 1500})
    plan = generate(constraints(days=1), values, legs)
    visits = [i.place_id for i in plan.days[0].items if i.kind == "visit"]
    assert visits == [v.id for v in values]
    assert all(leg.evidence == "provider_reported" for leg in plan.days[0].legs)


def test_keep_order_needs_day_groups():
    from app.planning_contracts import GenerateRequest

    ids = [candidate(n).id for n in (1, 2)]
    base = {"constraints": constraints(days=1).model_dump(mode="json"), "candidate_ids": ids}
    with pytest.raises(ValidationError):
        GenerateRequest.model_validate({**base, "keep_order": True})
    assert GenerateRequest.model_validate({**base, "day_groups": [ids], "keep_order": True})
