"""Dinner blocks and the evening rule for unchecked-hours indoor visits. Synthetic facts only."""

from datetime import time

import pytest
from planning_fixtures import DAY, candidate, constraints

from app.planning import generate, validate
from app.planning_contracts import Hours, LocalWindow, TripConstraints
from app.planning_time import instant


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
