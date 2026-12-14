"""Held-out synthetic cases for visit evidence, grounding and seasonal recommendations."""

from datetime import date, time
from types import SimpleNamespace

from planning_fixtures import DAY, candidate, constraints

from app.ingestion.normalize import current_coordinates
from app.planning import generate
from app.planning_contracts import Hours, LocalWindow
from app.trip_contracts import TripRequest
from app.trip_pipeline import best_name_match, cultural_prose, idea_fits
from app.visit_evidence import classify_visit, closure_window


def wikidate(day: str) -> dict:
    return {
        "time": f"+{day}T00:00:00Z",
        "precision": 11,
        "calendarmodel": "http://www.wikidata.org/entity/Q1985727",
    }


def test_relocated_collection_ignores_an_ended_preferred_coordinate():
    def claim(latitude, *, end=False):
        return {
            "rank": "preferred" if end else "normal",
            "qualifiers": {"P582": [{}]} if end else {},
            "mainsnak": {
                "datavalue": {
                    "value": {
                        "latitude": latitude,
                        "longitude": -0.1,
                        "globe": "http://www.wikidata.org/entity/Q2",
                    }
                }
            },
        }

    entity = {
        "modified": "2027-04-01T00:00:00Z",
        "claims": {"P625": [claim(51.5, end=True), claim(51.55)]},
    }
    assert current_coordinates(entity, precise=True)["latitude"] == 51.55


def test_office_is_unavailable_and_theatre_is_only_a_short_exterior():
    assert classify_visit("historic_building", ["corporate headquarters"]) == "unavailable"
    theatre = candidate(
        category="theatre",
        visit_kind=classify_visit("theatre", []),
        duration_minutes=120,
        hours=Hours(),
    )
    c = constraints(
        must_see_ids=[theatre.id],
        require_checked_hours=True,
        daily_window=LocalWindow(start=time(18), end=time(20)),
        indoor_until=time(17),
    )
    plan = generate(c, [theatre])
    (item,) = plan.days[0].items
    assert item.visit_kind == "event_venue" and item.entry_buffer_minutes == 0
    assert (item.end - item.start).total_seconds() == 1800
    assert not plan.report.hard_violations


def test_operating_theatre_museums_are_general_visits():
    assert classify_visit("theatre", ["medical museum", "operating theatre"]) == "general"
    assert (
        classify_visit("theatre", ["operating theatre"], "An Operating Theatre Museum") == "general"
    )
    assert classify_visit("historic_building", ["operating theatre"]) == "unknown"


def test_known_date_closure_overrides_hours_until_reopening():
    closed, reopened = closure_window([wikidate("2027-05-03")], [wikidate("2027-05-04")])
    museum = candidate(visit_kind="general", closed_from=closed, reopened_on=reopened)
    c = constraints(must_see_ids=[museum.id])
    assert c.date_from == DAY
    assert generate(c, [museum]).report.status == "infeasible"
    assert generate(c.model_copy(update={"date_from": reopened}), [museum]).days[0].items


def test_grounding_leaves_same_name_sites_unresolved():
    first = SimpleNamespace(id=1, name="St Mary Museum")
    second = SimpleNamespace(id=2, name="The St. Mary Museum")
    assert best_name_match("St Mary Museum", [first, second]) is None
    assert best_name_match("St Mary Museum", [first, first]) is first


def test_winter_family_ideas_keep_guided_walks_and_drop_seasonal_or_adult_only_ones():
    christmas_week = date(2027, 12, 20)
    family = TripRequest(intent="plan", with_children=True)
    assert idea_fits("Guided river walk", christmas_week, family)
    assert not idea_fits("Pedal boats on the lake", christmas_week, family)
    assert not idea_fits("Evening tour, adults only", christmas_week, family)
    assert idea_fits("Christmas market", christmas_week, family)


def test_narrated_operational_claims_do_not_reach_cultural_copy():
    assert (
        cultural_prose(
            "Explore the Roman remains. Tickets are available at 15:00. There is step-free access.",
            300,
        )
        == "Explore the Roman remains."
    )
