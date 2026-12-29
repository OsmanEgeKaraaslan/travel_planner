"""Frozen portfolio checks. Assertions inspect the result independently of its report."""

from datetime import timedelta

from planning_fixtures import DAY, SOURCE, candidate, constraints, matrix

from app.demo import load
from app.planning import generate
from app.planning_contracts import Hours, Snapshot


def test_walk_only_route_evidence_and_exterior_visit():
    theatre = candidate(1, visit_kind="event_venue", category="theatre", hours=Hours())
    museum = candidate(2, visit_kind="general")
    request = constraints(must_see_ids=[theatre.id, museum.id], max_walk_m_leg=200)
    plan = generate(request, [theatre, museum], matrix([theatre, museum]))
    day = plan.days[0]
    assert {item.place_id for item in day.items} == {theatre.id, museum.id}
    exterior = next(item for item in day.items if item.place_id == theatre.id)
    assert exterior.price_pence is None and exterior.entry_buffer_minutes == 0
    assert exterior.end - exterior.start <= timedelta(minutes=30)
    (leg,) = day.legs
    assert leg.distance_m == 200
    assert leg.evidence == "provider_reported" and SOURCE in leg.citations


def test_zero_budget_records_unknown_admission_without_certifying_the_total():
    museum = candidate(1, price_pence=None, price_evidence="unknown")
    request = constraints(must_see_ids=[museum.id], budget_pence=0, require_verified_budget=True)
    plan = generate(request, [museum])
    assert plan.days[0].items[0].price_pence is None
    assert plan.report.totals_by_day[DAY.isoformat()].unknown_cost_count == 1
    assert plan.report.status == "needs_clarification"


def test_source_revision_closure_prevents_a_required_visit():
    museum = candidate(1, closed_from=DAY, reopened_on=DAY + timedelta(days=1))
    request = constraints(must_see_ids=[museum.id], days=1)
    blocked = generate(request, [museum])
    assert not blocked.days[0].items
    assert blocked.report.status == "infeasible"
    reopened = generate(request.model_copy(update={"date_from": DAY + timedelta(days=1)}), [museum])
    assert [item.place_id for item in reopened.days[0].items] == [museum.id]


def test_static_demo_edit_and_conflict_match_their_labels():
    artifact = load()
    assert artifact is not None and artifact["live_execution"] is False
    examples = {row["slug"]: row["result"] for row in artifact["scenarios"]}
    base = Snapshot.model_validate(examples["london-provisional-plan"]["snapshot"])
    edit = examples["london-narrow-edit"]
    revised = Snapshot.model_validate(edit["snapshot"])
    blocked = Snapshot.model_validate(examples["london-infeasible-walk"]["snapshot"])
    assert base.report.status == "provisional"
    for day in base.days:
        assert any(item.kind == "visit" for item in day.items)
    assert all(candidate.citations and candidate.sources for candidate in base.candidates)
    assert base.days[1] == revised.days[1]
    assert len(edit["diff"]["removed_item_ids"]) == 1
    assert blocked.constraints.max_walk_m_leg == blocked.constraints.max_walk_m_day == 0
    assert len(blocked.constraints.must_see_ids) == 2
    assert blocked.report.status == "infeasible"
    assert any(i.code == "MUST_SEE_MISSING" for i in blocked.report.hard_violations)
