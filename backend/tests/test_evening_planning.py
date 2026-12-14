"""Dinner blocks and the evening rule for unchecked-hours indoor visits. Synthetic facts only."""

from datetime import UTC, date, datetime, time

import pytest
from planning_fixtures import DAY, candidate, constraints, matrix

from app.planning import generate, validate
from app.planning_contracts import Hours, LocalWindow, RouteFact, TripConstraints
from app.planning_time import instant, sunset


def test_christmas_transit_rejects_even_provider_reported_connections():
    places = [candidate(1, category="bridge"), candidate(2, category="square")]
    c = constraints(mode="transit", must_see_ids=[place.id for place in places]).model_copy(
        update={"date_from": date(2027, 12, 25)}
    )
    plan = generate(c, places, matrix(places))
    assert not plan.days[0].legs
    assert plan.report.status == "infeasible"
    assert "MUST_SEE_MISSING" in {issue.code for issue in plan.report.hard_violations}


def test_airport_transfer_can_run_before_lunch_and_the_first_visit():
    museum = candidate(duration_minutes=180, hours=Hours())
    airport = {"latitude": 51.47, "longitude": -0.48}
    c = evening(
        time(19),
        mode="transit",
        first_day_start=time(10),
        indoor_until=time(17),
        first_day_origin=airport,
        last_day_destination=airport,
        must_see_ids=[museum.id],
    )
    connection = RouteFact(
        duration_s=4800,
        evidence="provider_reported",
        citations=["https://tfl.gov.uk/"],
    )
    plan = generate(
        c,
        [museum],
        {
            ("start", str(museum.id)): connection,
            (str(museum.id), "end"): connection,
        },
    )
    day = plan.days[0]
    assert [item.kind for item in day.items] == ["break", "visit"]
    assert day.legs[0].end <= day.items[0].start
    assert day.legs[-1].to_id == "end"
    assert not plan.report.hard_violations


def evening(end, **overrides):
    c = constraints(**overrides)
    c.daily_window = LocalWindow(start=time(9), end=end)
    c.meal_window = LocalWindow(start=time(12, 30), end=time(14))
    c.dinner_window = LocalWindow(start=time(18, 30), end=time(20, 30))
    return c


def breaks(plan):
    return [i for i in plan.days[0].items if i.kind == "break"]


def test_dinner_break_joins_only_days_that_run_into_the_evening():
    late = generate(evening(time(21, 30)), [candidate(1), candidate(2)])
    assert not late.report.hard_violations
    assert [b.name for b in breaks(late)] == ["Unbooked meal break", "Unbooked dinner break"]
    assert breaks(late)[1].start == instant(DAY, time(18, 30))
    # 18:30-19:00 leaves less than the 45 meal minutes: lunch only.
    usual = generate(evening(time(19)), [candidate(1)])
    assert not usual.report.hard_violations
    assert [b.name for b in breaks(usual)] == ["Unbooked meal break"]


def test_missing_dinner_break_is_a_violation():
    plan = generate(evening(time(21, 30)), [candidate(1)])
    plan.days[0].items = [i for i in plan.days[0].items if "dinner" not in i.name]
    assert "MEAL_REQUIRED" in {v.code for v in validate(plan).hard_violations}


def test_dinner_window_must_follow_lunch():
    with pytest.raises(ValueError, match="Dinner window"):
        TripConstraints(
            destination_id=constraints().destination_id,
            date_from=DAY,
            dinner_window=LocalWindow(start=time(13), end=time(15)),
        )


def test_unchecked_indoor_visits_end_by_the_evening_cutoff():
    museum = candidate(1, hours=Hours(), duration_minutes=60)
    bridge = candidate(2, category="bridge", hours=Hours(), duration_minutes=20)
    checked = candidate(3, duration_minutes=60)  # official hours 09:00-18:00

    def afternoon(cutoff):
        c = constraints(indoor_until=cutoff)
        c.daily_window = LocalWindow(start=time(16, 30), end=time(19))
        return c

    plan = generate(afternoon(time(17)), [museum, bridge, checked])
    names = {i.name for i in plan.days[0].items}
    assert museum.name not in names  # 16:30 + 70 min runs past 17:00, hours unchecked
    assert {bridge.name, checked.name} <= names  # seen outside / hours known
    assert not plan.report.hard_violations
    assert any("end by 17:00" in a for a in plan.report.assumptions)
    # Without the rule the museum fits the window.
    assert museum.name in {i.name for i in generate(afternoon(None), [museum]).days[0].items}


def test_validation_rejects_a_late_unchecked_indoor_visit():
    museum = candidate(1, hours=Hours(), duration_minutes=60)
    c = constraints()
    c.daily_window = LocalWindow(start=time(16, 30), end=time(19))
    plan = generate(c, [museum])
    plan.constraints.indoor_until = time(17)
    assert "INDOOR_EVENING" in {v.code for v in validate(plan).hard_violations}


def test_sunset_is_computed_for_the_date_and_place():
    london = (51.5074, -0.1278)
    june, december = sunset(date(2027, 6, 21), *london), sunset(date(2027, 12, 21), *london)
    assert abs(june - datetime(2027, 6, 21, 20, 21, tzinfo=UTC)).total_seconds() < 300
    assert abs(december - datetime(2027, 12, 21, 15, 53, tzinfo=UTC)).total_seconds() < 300


def test_unchecked_parks_stay_open_until_dusk_not_the_indoor_cutoff():
    park = candidate(1, category="park", hours=Hours(), duration_minutes=60)
    museum = candidate(2, hours=Hours(), duration_minutes=60)

    def late(day, start):
        c = constraints(indoor_until=time(17), indoor_from=time(10))
        c.date_from = day
        c.daily_window = LocalWindow(start=start, end=time(19, 30))
        return c

    may = generate(late(DAY, time(16, 30)), [park, museum])
    names = {i.name for i in may.days[0].items}
    assert park.name in names and museum.name not in names  # May sunset is after 20:00
    assert not may.report.hard_violations
    assert any("sunset" in a for a in may.report.assumptions)
    winter = generate(late(date(2027, 12, 10), time(15)), [park])
    assert park.name not in {i.name for i in winter.days[0].items}  # dark by about 15:50
    early = generate(late(DAY, time(9)), [park])
    assert early.days[0].items[0].start == instant(DAY, time(9))  # no wait for 10:00


def test_lunch_floats_after_a_long_morning_visit():
    museum = candidate(1, duration_minutes=200)  # 09:00-12:30 with the entry buffer
    c = evening(time(19))
    plan = generate(c, [museum])
    lunch = breaks(plan)[0]
    visit = next(i for i in plan.days[0].items if i.kind == "visit")
    assert not plan.report.hard_violations
    assert lunch.start >= visit.end  # lunch waits for the visit instead of cutting it
    assert lunch.start <= instant(DAY, time(13, 15))  # and stays inside 12:30-14:00


def test_holiday_closures_keep_indoor_visits_off_christmas_day():
    from datetime import date

    christmas = date(2026, 12, 25)
    museum = candidate(1, hours=Hours(), duration_minutes=60)
    weekly = candidate(3, duration_minutes=60)  # dated hours only cover 2027 fixture dates
    bridge = candidate(2, category="bridge", hours=Hours(), duration_minutes=20)
    c = TripConstraints(
        destination_id=constraints().destination_id,
        date_from=christmas,
        meal_window=None,
        allow_estimated_walking=True,
        closed_dates=[christmas],
    )
    names = {i.name for i in generate(c, [museum, weekly, bridge]).days[0].items}
    assert names == {bridge.name}
    assert any("25 Dec" in a for a in generate(c, [bridge]).report.assumptions)


def test_unchecked_indoor_visits_wait_for_opening_time():
    museum = candidate(1, hours=Hours(), duration_minutes=60)
    bridge = candidate(2, category="bridge", hours=Hours(), duration_minutes=20)
    c = constraints(indoor_from=time(10))
    c.daily_window = LocalWindow(start=time(7), end=time(12))
    plan = generate(c, [museum, bridge])
    starts = {i.name: i.start for i in plan.days[0].items}
    assert starts[museum.name] >= instant(DAY, time(10))  # not at 07:00
    assert starts[bridge.name] < instant(DAY, time(10))  # outdoor sights can come first
    assert any("start from 10:00" in a for a in plan.report.assumptions)


def test_a_must_see_that_no_longer_fits_in_order_displaces_a_lesser_visit():
    first = candidate(1, duration_minutes=110, day=0, order=0)
    must = candidate(2, duration_minutes=110, day=0, order=1)
    c = constraints(must_see_ids=[must.id])
    c.daily_window = LocalWindow(start=time(9), end=time(13))
    plan = generate(c, [first, must])
    names = [i.name for i in plan.days[0].items if i.kind == "visit"]
    assert names == [must.name]  # both cannot fit; the must-see stays
    assert "MUST_SEE_MISSING" not in {v.code for v in plan.report.hard_violations}
