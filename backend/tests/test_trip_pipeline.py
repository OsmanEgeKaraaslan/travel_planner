"""Understand -> retrieve -> select -> plan -> narrate with synthetic model replies only."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from agent_fixtures import actor, configure_live
from sqlalchemy import select, text

from app.agent_contracts import TurnInput
from app.agent_models import AgentRun, ToolExecution
from app.trip_contracts import TripRequest
from app.trip_pipeline import (
    NOT_A_FILLER,
    TripPipeline,
    backstop,
    interest_categories,
    mention_words,
)

pytestmark = pytest.mark.integration

LONDON = uuid.UUID(int=84)


def request(**changes):
    return TripRequest.model_validate({"intent": "plan", **changes})


def needs_by_name(needs):
    return {n.need: n for n in needs}


def test_request_validation_keeps_only_known_shapes():
    parsed = request(
        interests=["  royal   history ", "Royal history", "x" * 200],
        avoid_categories=["museum", "nightclub"],
        other_needs=["avoid crowds"],
    )
    assert parsed.interests == ["royal history", "x" * 80]
    assert parsed.avoid_categories == ["museum"]  # Unknown categories are dropped.
    with pytest.raises(ValueError):
        TripRequest.model_validate({"intent": "book a hotel"})


def test_constraints_map_needs_and_report_what_cannot_be_checked():
    pipeline = TripPipeline(service=None)
    past = datetime.now(UTC).date() - timedelta(days=3)
    constraints, needs = pipeline.constraints(
        request(
            date_from=past.isoformat(),
            accessibility="wheelchair",
            diet=["halal"],
            unsupported_places=["Paris"],
            other_needs=["avoid crowds"],
            first_day_start="13:00",
        ),
        LONDON,
        consent=False,
        must_see={"Atlantis": None},
    )
    assert constraints["mode"] == "transit"
    assert constraints["accessibility_required"] is True
    assert constraints["max_walk_m_leg"] == 400 and constraints["max_walk_m_day"] == 1500
    assert constraints["date_from"] > past.isoformat()
    by = needs_by_name(needs)
    assert by["halal food"].status == "partly"
    assert by["Accessibility"].status == "partly"
    assert by["Paris"].status == "not_applied"
    assert by["avoid crowds"].status == "not_verifiable"
    assert by["Must see: Atlantis"].status == "not_applied"
    assert by["Trip dates"].status == "not_applied"
    assert by["Travel between stops"].status == "not_applied"  # no consent given
    assert by["Arrival and departure times"].status == "applied"
    assert constraints["first_day_start"] == "13:00"


def test_interest_words_name_catalogue_categories():
    assert interest_categories(["Bridges", "royal history"]) == ["bridge", "palace", "castle"]
    assert interest_categories(["photo spots"])[0] == "tourist_attraction"
    assert interest_categories(["street food"]) == []


def test_named_category_adds_its_best_known_eligible_places(service, db):
    london = service.trip.london()
    assert london is not None
    eligible = service.trip.famous(london, 50, category="museum")
    assert eligible
    star = eligible[-1]["entity_id"]
    with db.begin() as session:
        session.execute(text("UPDATE places SET popularity = 999 WHERE id = :i"), {"i": star})
    found = service.trip.famous(london, 3, category="museum")
    assert found[0]["entity_id"] == star  # popularity order, eligibility kept
    candidates, _ = service.trip.retrieve(request(interests=["museums"]), london)
    assert str(star) in [c["id"] for c in candidates][:18]


def test_a_must_see_matches_a_close_wording_of_its_catalogue_name(service, monkeypatch):
    london = service.trip.london()
    assert london is not None
    real = service.trip.famous(london, 1)[0]
    search = service.tools.search.search

    def renamed(request):
        found = search(request)
        if request.query == "Synthetic Tennis Museum":
            # The catalogue's name has a word more than the user wrote.
            hits = list(search(request.model_copy(update={"query": real["name"]})).results)
            hit = next(h for h in hits if h.id == real["entity_id"])
            hit = hit.model_copy(update={"name": "Synthetic Lawn Tennis Museum"})
            found = found.model_copy(update={"results": [hit]})
        return found

    monkeypatch.setattr(service.tools.search, "search", renamed)
    _, must_see = service.trip.retrieve(
        request(interests=[], must_see=["Synthetic Tennis Museum"]), london
    )
    assert must_see == {"Synthetic Tennis Museum": str(real["entity_id"])}


def test_general_requests_draw_from_the_travel_guide(service, db, monkeypatch):
    from datetime import UTC, datetime

    import app.trip_pipeline as trip_module
    from app.knowledge import GuideListing, SourceRecord
    from app.trip_pipeline import generic_interest

    assert generic_interest("famous landmarks") and generic_interest("photo spots")
    assert not generic_interest("Roman history") and not generic_interest("bridges")
    london = service.trip.london()
    with db() as session:
        records = session.execute(
            select(SourceRecord.external_id, SourceRecord.place_id).where(
                SourceRecord.provider == "wikidata", SourceRecord.place_id.is_not(None)
            )
        ).all()
    qid, listed = records[0]
    with db.begin() as session:
        session.add(
            GuideListing(
                page="London/Synthetic",
                revision="1",
                kind="see",
                name="Synthetic listing",
                qid=qid,
                category="museum",
                licence="CC BY-SA 4.0",
                retrieved_at=datetime.now(UTC),
            )
        )
    monkeypatch.setattr(trip_module, "MIN_POOL", 1)
    candidates, _ = service.trip.retrieve(request(interests=["famous landmarks"]), london)
    assert candidates and all(c.get("guide") for c in candidates)
    assert str(listed) in [c["id"] for c in candidates]


def test_a_timed_out_search_is_skipped_not_fatal(service, monkeypatch):
    from sqlalchemy.exc import OperationalError

    london = service.trip.london()
    search = service.tools.search.search

    def flaky(request):
        if request.query == "Roman history":
            raise OperationalError("SELECT", {}, Exception("canceling statement due to timeout"))
        return search(request)

    monkeypatch.setattr(service.tools.search, "search", flaky)
    candidates, _ = service.trip.retrieve(request(interests=["Roman history"]), london)
    assert candidates  # the other searches still supply candidates


def test_proposed_names_match_catalogue_names_closely():
    from types import SimpleNamespace

    from app.trip_pipeline import best_name_match, name_key

    names = ("Westminster Abbey", "St Paul's Cathedral", "Tate Modern")
    hits = [SimpleNamespace(id=index, name=name) for index, name in enumerate(names)]
    assert name_key("The Saint Paul's  Cathedral") == name_key("St Paul's Cathedral")
    assert best_name_match("Saint Paul's Cathedral", hits).name == "St Paul's Cathedral"
    assert best_name_match("Westminster", hits) is None  # not "Westminster Abbey"
    assert best_name_match("Tate Modern gallery", hits).name == "Tate Modern"
    assert best_name_match("Sky Garden", hits) is None


def test_proposed_names_ground_through_wikidata_aliases(service, db):
    from app.knowledge import SourceAssertion, SourceRecord

    london = service.trip.london()
    with db() as session:
        record = session.scalar(
            select(SourceRecord).where(
                SourceRecord.provider == "wikidata", SourceRecord.external_id == "Q900001"
            )
        )
        assertion = session.scalar(
            select(SourceAssertion).where(
                SourceAssertion.source_id == record.id,
                SourceAssertion.key == "aliases",
                SourceAssertion.revision == record.revision,
            )
        )
    with db.begin() as session:
        if assertion is None:
            from datetime import UTC, datetime

            session.add(
                SourceAssertion(
                    source_id=record.id,
                    revision=record.revision,
                    key="aliases",
                    value=["Synthetic Hall of Wonders"],
                    pointer="/aliases",
                    observed_at=datetime.now(UTC),
                )
            )
        else:
            session.get(SourceAssertion, assertion.id).value = ["Synthetic Hall of Wonders"]
    found = service.trip.ground("Synthetic Hall of Wonders", london, [])
    assert found is not None and found["name"] == "Synthetic Museum"
    assert service.trip.ground("Synthetic Hall", london, []) is None


def test_long_guide_text_is_cut_at_a_word():
    from app.trip_pipeline import short_text

    assert short_text("A tour of the theatre in winter months", 24) == "A tour of the theatre…"
    assert short_text("Short text", 24) == "Short text"


def test_backstop_keeps_safety_needs_the_model_missed():
    message = "Muslim family, 2 days. Our son uses a wheelchair, and we only eat halal."
    missed = request(other_needs=[message], diet=["halal"])
    fixed = backstop(missed, [message])
    assert fixed.accessibility == "wheelchair" and fixed.with_children
    assert fixed.other_needs == []  # the copied message is not a need of its own
    plain = request(other_needs=["avoid crowds"])
    assert backstop(plain, ["Two adults, avoid crowds please."]) == plain
    assert (
        backstop(request(), ["Sonum tekerlekli sandalye kullanıyor"]).accessibility == "wheelchair"
    )


def test_cuisines_are_known_values_and_reported_as_partly_covered():
    parsed = request(cuisines=["british", "chinese", "martian", "vegan_food"])
    assert parsed.cuisines == ["british", "chinese"]
    _, needs = TripPipeline(service=None).constraints(parsed, LONDON, True, {})
    need = needs_by_name(needs)["British and chinese food"]
    assert need.status == "partly" and "in turn" in need.detail


def test_dates_the_user_wrote_override_a_misread_date():
    from app.trip_pipeline import stated_dates

    assert stated_dates("2 days from April 8, back on the 10th") == [(4, 8)]
    assert stated_dates("18 Aralık'tan itibaren 3 gün") == [(12, 18)]
    assert stated_dates("land on Friday December 18, fly home Dec 20th") == [(12, 18), (12, 20)]
    assert stated_dates("we may visit 2 museums") == []
    misread = request(date_from="2027-04-10", days=2)
    assert backstop(misread, ["2 days from April 8"]).date_from.isoformat() == "2027-04-08"
    kept = request(date_from="2026-12-01", days=2)
    corrected = "November 30 2026... sorry, December 1"
    assert backstop(kept, [corrected]).date_from == kept.date_from  # a written date stays


def test_holiday_dates_are_passed_to_the_planner():
    from datetime import date

    from app.trip_pipeline import holiday_closures

    assert holiday_closures(date(2026, 12, 24), 4) == [
        date(2026, 12, 24),
        date(2026, 12, 25),
        date(2026, 12, 26),
    ]
    assert holiday_closures(date(2027, 3, 1), 3) == []


def test_interest_words_match_word_starts_only():
    assert interest_categories(["old bookshops"]) == []
    assert interest_categories(["shopping"])[0] == "street"
    _, needs = TripPipeline(service=None).constraints(
        request(interests=["old bookshops"]), LONDON, True, {}
    )
    assert "Shopping" not in needs_by_name(needs)


def test_airport_return_time_leaves_room_for_the_transfer():
    copied = request(date_from="2027-01-05", days=1, last_day_end="17:00")
    said = "I can leave Heathrow at 10:00 on January 5 and must be back by 17:00."
    assert backstop(copied, [said]).last_day_end.isoformat() == "15:45:00"
    city = "Back at our hotel by 17:00 please, January 5."
    assert backstop(copied, [city]).last_day_end.isoformat() == "17:00:00"


def test_impossible_airport_arrival_explains_deadline_separately_from_sightseeing_cutoff():
    parsed = request(
        airport_arrival_at="16:00", airport_return_by="17:00", last_day_end="14:00", days=1
    )
    pipeline = TripPipeline(service=None)
    constraints, needs = pipeline.constraints(parsed, LONDON, True, {})
    block = pipeline.planning_block(parsed, constraints, needs)
    assert block is not None
    assert block[0] == "infeasible"
    assert "latest sightseeing time of 14:00" in block[1]
    assert "back at the airport by 17:00" in block[1]


def test_language_is_a_two_letter_code_used_for_explanations():
    assert request(language="TR").language == "tr"
    assert request().language == "en"
    assert request(language="1!").language == "en"


def test_daily_hours_default_clamp_and_join_the_plan():
    from app.planning_contracts import TripConstraints

    plain, needs = TripPipeline(service=None).constraints(request(), LONDON, True, {})
    assert plain["daily_window"] == {"start": "09:00", "end": "19:00"}
    assert plain["dinner_window"] == {"start": "18:30", "end": "20:30"}
    assert plain["indoor_until"] == "17:00"
    assert "Daily hours" not in needs_by_name(needs)
    late, needs = TripPipeline(service=None).constraints(
        request(day_start="10:30", day_end="21:30"), LONDON, True, {}
    )
    assert late["daily_window"] == {"start": "10:30", "end": "21:30"}
    hours = needs_by_name(needs)["Daily hours"]
    assert hours.status == "applied" and "After 17:00" in hours.detail
    parsed = TripConstraints.model_validate(late)
    assert [label for label, _ in parsed.meal_blocks(parsed.date_from)] == ["meal", "dinner"]
    # Only impossible hours are refused: an early start stays, ending after 23:30 does not.
    odd, needs = TripPipeline(service=None).constraints(
        request(day_start="05:00", day_end="23:45"), LONDON, True, {}
    )
    assert odd["daily_window"] == {"start": "05:00", "end": "19:00"}
    assert needs_by_name(needs)["Daily hours"].status == "partly"
    afternoon, _ = TripPipeline(service=None).constraints(
        request(day_start="18:00"), LONDON, True, {}
    )
    assert afternoon["daily_window"] == {"start": "18:00", "end": "20:00"}  # two hours at least


def test_long_days_aim_for_more_stops():
    from app.trip_pipeline import day_stops, runs_into_evening

    assert day_stops(request()) == 5  # 09:00-19:00 at normal pace
    assert day_stops(request(day_end="21:30")) == 6  # 12.5 hours; six visits a day at most
    assert day_stops(request(with_children=True, day_start="10:30", day_end="16:00")) == 4
    assert runs_into_evening(request()) and not runs_into_evening(request(day_end="16:30"))
    # Limited walking or accessibility: four stops a day, however long the day.
    assert day_stops(request(walking="low", day_end="21:30")) == 4
    assert day_stops(request(accessibility="wheelchair")) == 4


def test_late_arrival_becomes_an_evening_and_tiny_days_are_left_free():
    from datetime import date, time

    from app.planning_contracts import TripConstraints
    from app.trip_pipeline import arrival_departure

    day = date(2026, 12, 18)
    # Landing at 16:00 means sightseeing from about 18:00: an evening, not 09:00.
    late, need = arrival_departure(request(first_day_start="18:00"), day, 2, time(9), time(19))
    assert late["first_day_start"] == "18:00" and late["first_day_end"] == "21:00"
    assert need.status == "applied" and "evening" in need.detail
    window = TripConstraints.model_validate(
        {"destination_id": str(LONDON), "date_from": day.isoformat(), "days": 2, **late}
    ).window(day)
    assert (window.start, window.end) == (time(18), time(21))
    # After 22:00 the first day is a travel day; the plan starts the next morning.
    free, need = arrival_departure(request(first_day_start="22:30"), day, 3, time(9), time(19))
    assert free["date_from"] == "2026-12-19" and free["days"] == 2
    assert "first_day_start" not in free and need.status == "applied"
    # A 09:30 departure leaves nothing to visit on the last day.
    gone, _ = arrival_departure(request(last_day_end="09:30"), day, 3, time(9), time(19))
    assert gone["days"] == 2 and "last_day_end" not in gone
    # One day that cannot hold an hour is reported, not forced.
    none, need = arrival_departure(request(first_day_start="22:30"), day, 1, time(9), time(19))
    assert need.status == "not_applied" and none["days"] == 1
    # An early first-day start opens the day earlier (live: "I start at 7am" became 09:00).
    early, need = arrival_departure(request(first_day_start="07:00"), day, 1, time(9), time(19))
    assert early["first_day_start"] == "07:00" and need.status == "applied"
    start = (
        TripConstraints.model_validate(
            {"destination_id": str(LONDON), "date_from": day.isoformat(), "days": 1, **early}
        )
        .window(day)
        .start
    )
    assert start == time(7)
    # Ordinary hints narrow the day as before.
    usual, _ = arrival_departure(
        request(first_day_start="11:00", last_day_end="16:00"), day, 2, time(9), time(19)
    )
    assert usual["first_day_start"] == "11:00" and usual["last_day_end"] == "16:00"
    assert "first_day_end" not in usual


def test_shopping_is_reported_and_mapped_to_markets():
    assert interest_categories(["shopping"]) == ["street", "market"]
    _, needs = TripPipeline(service=None).constraints(
        request(interests=["shopping", "famous landmarks"]), LONDON, True, {}
    )
    shopping = needs_by_name(needs)["Shopping"]
    assert shopping.status == "partly" and "markets" in shopping.detail


def test_interest_mentions_are_plain_content_words():
    assert mention_words("Castles") == ["castle"]
    assert mention_words("fun activities for kids") == []  # nothing specific to match
    assert mention_words("street food; DROP TABLE") == ["street", "food", "drop"]
    assert mention_words("churches") == ["church"]


def test_mentions_and_spares_use_eligible_places_only(service, db):
    london = service.trip.london()
    every = service.trip.famous(london, 50)
    assert every
    word = next(w for w in "synthetic museum fixture".split())
    mentioned = service.trip.famous(london, 50, mention=[word])
    assert {r["entity_id"] for r in mentioned} <= {r["entity_id"] for r in every}
    with pytest.raises(ValueError):
        service.trip.famous(london, 5, mention=["%"])
    star = every[0]
    with db.begin() as session:
        session.execute(
            text("UPDATE places SET popularity = 999 WHERE id = :i"), {"i": star["entity_id"]}
        )
    centre = (float(star["latitude"]), float(star["longitude"]))
    spares = service.trip.spares(london, [centre], set(), [])
    assert str(star["entity_id"]) in [c["id"] for c in spares]
    assert spares[0]["citations"]  # resolved through search, so evidence is kept
    assert not service.trip.spares(london, [centre], {str(star["entity_id"])}, [star["category"]])
    # A place typed as a stock exchange, office or station is no filler (live: LSE and
    # the London Stock Exchange got 70 minutes each "if time allows").
    with db.begin() as session:
        assertion = session.execute(text("SELECT id FROM source_assertions LIMIT 1")).scalar()
        session.execute(
            text(
                "INSERT INTO entity_tags (id, place_id, kind, external_id, label, assertion_id) "
                "VALUES (:id, :p, 'type', 'Q11691', 'stock exchange', :a)"
            ),
            {"id": uuid.uuid4(), "p": star["entity_id"], "a": assertion},
        )
    assert str(star["entity_id"]) not in [
        c["id"] for c in service.trip.spares(london, [centre], set(), [])
    ]


def test_transit_by_default_and_walking_only_when_the_user_wants_it():
    pipeline = TripPipeline(service=None)
    low, _ = pipeline.constraints(request(walking="low", days=2), LONDON, True, {})
    normal, _ = pipeline.constraints(request(days=2), LONDON, True, {})
    keen, _ = pipeline.constraints(request(walking="keen", days=2), LONDON, True, {})
    assert (low["mode"], low["max_walk_m_leg"]) == ("transit", 800)
    assert (normal["mode"], normal["max_walk_m_leg"]) == ("transit", 2000)
    # Live: on foot with a 2 km leg cap, keen walkers' days ended at 16:00. They take
    # transit (TfL walks short hops) with a larger daily walking allowance.
    assert (keen["mode"], keen["max_walk_m_leg"]) == ("transit", 2000)
    assert keen["max_walk_m_day"] > normal["max_walk_m_day"]
    # Lunch has slack for real legs a few minutes longer than their estimates.
    assert normal["meal_window"] == {"start": "12:00", "end": "14:30"}


def test_interests_the_user_never_mentioned_are_dropped():
    message = (
        "I will visit london for 3 nights. I have visited before and went to big ben, "
        "st paul and buckingham palace. I want to see other popular places."
    )
    invented = request(interests=["good food", "photography spots"], language="en")
    assert backstop(invented, [message]).interests == ["famous landmarks"]
    mixed = request(interests=["war history", "photography"], language="en")
    assert backstop(mixed, ["War history please"]).interests == ["war history"]
    plural = request(interests=["art galleries"], language="en")
    assert backstop(plural, ["We love the gallery scene"]).interests == ["art galleries"]
    turkish = request(interests=["war history"], language="tr")
    assert backstop(turkish, ["Savaş tarihi seviyorum"]).interests == ["war history"]


def test_places_already_seen_are_excluded_and_reported():
    pipeline = TripPipeline(service=None)
    seen = str(uuid.uuid4())
    constraints, needs = pipeline.constraints(
        request(visited=["St Paul's", "Atlantis"], days=2),
        LONDON,
        True,
        {},
        {"St Paul's": seen, "Atlantis": None},
    )
    assert constraints["excluded_place_ids"] == [seen]
    named = needs_by_name(needs)
    assert named["Places you have already seen"].status == "applied"
    assert "St Paul's" in named["Places you have already seen"].detail
    assert "Atlantis" in named["Other places you have seen"].detail


def test_visited_names_resolve_to_catalogue_places(service):
    london = service.trip.london()
    every = service.trip.famous(london, 5)
    star = every[0]
    found = service.trip.visited(request(visited=[star["name"], "Nowhere Hall"]), london)
    assert found == {star["name"]: str(star["entity_id"]), "Nowhere Hall": None}


def test_places_to_skip_and_disliked_themes_are_reported():
    pipeline = TripPipeline(service=None)
    skip = str(uuid.uuid4())
    constraints, needs = pipeline.constraints(
        request(avoid_places=["London Eye", "Atlantis"], avoid_themes=["modern art"]),
        LONDON,
        True,
        {},
        {},
        {"London Eye": skip, "Atlantis": None},
    )
    assert constraints["excluded_place_ids"] == [skip]
    named = needs_by_name(needs)
    assert named["Places you asked to skip"].status == "applied"
    assert "Atlantis" in named["Other places to skip"].detail
    assert named["Things you dislike: modern art"].status == "partly"


def test_base_and_areas_are_reported_with_what_was_applied():
    from app.trip_bounds import Bounds, Zone

    croydon = Zone(said="Croydon", label="Croydon", latitude=51.37, longitude=-0.11, radius_m=1200)
    city = Zone(said="the City", label="City of London", latitude=51.5, longitude=-0.09)
    bounds = Bounds(avoid=[city], base=croydon, reach_m=14_500, unknown=["Narnia"])
    _, needs = TripPipeline(service=None).constraints(
        request(base="Croydon", max_travel_minutes=60, avoid_areas=["the City", "Narnia"]),
        LONDON,
        True,
        {},
        bounds=bounds,
    )
    named = needs_by_name(needs)
    assert "about 14 km of Croydon" in named["Within 60 minutes of Croydon"].detail
    assert named["Areas to avoid"].status == "applied"
    assert "City of London" in named["Areas to avoid"].detail
    assert "Narnia" in named["Areas not recognised"].detail
    loose = Bounds(base=croydon)
    _, needs = TripPipeline(service=None).constraints(
        request(base="Croydon"), LONDON, True, {}, bounds=loose
    )
    assert needs_by_name(needs)["Staying in Croydon"].status == "partly"


def test_christmas_day_warns_that_transport_does_not_run():
    pipeline = TripPipeline(service=None)
    year = datetime.now(UTC).year + 1
    _, needs = pipeline.constraints(request(date_from=f"{year}-12-24", days=3), LONDON, True, {})
    assert needs_by_name(needs)["Christmas Day"].status == "partly"


def test_new_request_fields_are_bounded():
    trip = request(
        base="  my friend's flat in   Walthamstow ",
        max_travel_minutes=600,
        areas=["Camden", "camden", "Soho", "Brixton", "Kew", "Hackney"],
        avoid_themes=["royal"] * 2 + ["modern art"],
    )
    assert trip.base == "my friend's flat in Walthamstow"
    assert trip.max_travel_minutes is None
    assert trip.areas == ["Camden", "Soho", "Brixton", "Kew"]
    assert trip.avoid_themes == ["royal", "modern art"]


def test_areas_resolve_from_the_stored_wikidata_areas(service, db):
    from app.ingestion import areas

    areas.store(
        db,
        [
            {
                "qid": "Q900311",
                "name": "Synthetic Walthamstow",
                "aliases": ["Walthamstow"],
                "kind": "area",
                "latitude": 51.583,
                "longitude": -0.02,
                "radius_m": 1200,
            },
            {
                "qid": "Q900312",
                "name": "City of London",
                "aliases": ["the City"],
                "kind": "city",
                "latitude": 51.5155,
                "longitude": -0.0922,
                "radius_m": 960,
            },
        ],
    )
    pipeline = TripPipeline(service)
    bounds = pipeline.bounds(
        request(
            base="Walthamstow",
            max_travel_minutes=45,
            avoid_areas=["the City"],
            areas=["Atlantis"],
        )
    )
    assert bounds.base.label == "Synthetic Walthamstow"
    assert bounds.reach_m == pytest.approx(9167, abs=1)
    assert [z.label for z in bounds.avoid] == ["City of London"]
    assert bounds.unknown == ["Atlantis"]
    assert not bounds.allows(51.5138, -0.0984)  # in the City
    assert not bounds.allows(51.4787, -0.2956)  # Kew, far from the base


def test_disliked_themes_types_and_interest_mentions_use_place_descriptions(service, db):
    from app.models import Place

    with db.begin() as session:
        extra = Place(
            name="SYNTHETIC burial ground", primary_category="park", latitude=51.5, longitude=-0.1
        )
        session.add(extra)
        session.flush()
        first = session.execute(
            text("SELECT id FROM places WHERE id != :e LIMIT 1"), {"e": extra.id}
        )
        ids = [str(first.scalar()), str(extra.id)]
        assertion = session.execute(text("SELECT id FROM source_assertions LIMIT 1")).scalar()
        for place_id, label in [(ids[0], "gentlemen's club"), (ids[1], "cemetery")]:
            session.execute(
                text(
                    "INSERT INTO entity_tags (id, place_id, kind, external_id, label, "
                    "assertion_id) VALUES (:id, :p, 'type', 'Q1', :l, :a)"
                ),
                {"id": uuid.uuid4(), "p": place_id, "l": label, "a": assertion},
            )
    pipeline = service.trip
    assert pipeline.not_stops(ids) == {ids[0]}
    assert pipeline.unvisitable(ids) == {ids[0]}  # a club is no filler either
    assert re.search(NOT_A_FILLER, "wax museum") and re.search(NOT_A_FILLER, "cricket field")
    candidates = [
        {"id": ids[0], "name": "Tate Modern", "about": "A gallery of modern and contemporary art."},
        {"id": ids[1], "name": "Highgate", "about": "Victorian burial ground in north London."},
    ]
    assert pipeline.clashing(candidates, ["modern art"]) == {ids[0]}
    assert pipeline.clashing(candidates, ["tourist traps"]) == set()  # no describing word
    assert pipeline.clashing(candidates, ["royal"]) == set()
    contemporary = [{"id": ids[1], "name": "Saatchi", "about": "Contemporary art gallery."}]
    assert pipeline.clashing(contemporary, ["modern art"]) == {ids[1]}
    pipeline.relate(candidates, ["cemeteries", "famous landmarks"])
    assert candidates[1]["matches"] == ["cemeteries"]  # from its Wikidata type
    assert "matches" not in candidates[0]


def gemini_reply(payload):
    return {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {"role": "model", "parts": [{"text": json.dumps(payload)}]},
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 100,
            "candidatesTokenCount": 20,
            "totalTokenCount": 120,
        },
    }


def scripted(answers, other=None):
    """Answer each structured call by schema; anything else goes to `other`."""
    calls = {"gemini": [], "geoapify": []}

    def handler(request):
        host = urlsplit(str(request.url)).netloc
        if host == "api.geoapify.com":
            calls["geoapify"].append(request)
            circle = parse_qs(urlsplit(str(request.url)).query)["filter"][0]
            lon, lat, _ = circle.removeprefix("circle:").split(",")
            feature = {
                "geometry": {"coordinates": [float(lon), float(lat)]},
                "properties": {
                    "name": "SYNTHETIC green cafe",
                    "place_id": "syn-veg",
                    "categories": ["catering.restaurant", "vegetarian", "wheelchair.yes"],
                },
            }
            return httpx.Response(200, json={"features": [feature]})
        body = json.loads(request.content)
        calls["gemini"].append(body)
        schema = body.get("generationConfig", {}).get("responseJsonSchema")
        if schema is None:
            return httpx.Response(200, json=other())
        required = set(schema.get("required", []))
        step = (
            "understand"
            if "intent" in required
            else "select"
            if required == {"stops"}
            else "narrate"
        )
        return httpx.Response(200, json=gemini_reply(answers[step]))

    return handler, calls


def run_live(service, db, message, consent=True):
    owner, conversation = actor(db)
    run_id, _ = service.admit(
        owner,
        conversation,
        uuid.uuid4().hex,
        TurnInput(message=message, mode="live", allow_estimated_walking=consent),
        "192.0.2.30",
    )
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        rows = list(
            session.scalars(
                select(ToolExecution)
                .where(ToolExecution.run_id == run_id)
                .order_by(text("CAST(split_part(logical_key, ':', 2) AS integer)"))
            )
        )
    return run, rows


def test_plan_pipeline_uses_three_model_calls_and_validates_every_answer(service, db):
    configure_live(service, db, "gemini", pipeline=True)
    configure_live(service, db, "geoapify", pipeline=True)
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    handler, calls = scripted(
        {
            "understand": {
                "intent": "plan",
                "date_from": tomorrow,
                "days": 1,
                "interests": ["synthetic museum"],
                "must_see": [],
                "diet": ["vegetarian"],
                "other_needs": ["avoid crowds"],
            },
            "select": {
                "stops": [
                    {"name": "The Synthetic Museum", "reason": "Matches your museum interest."},
                    {"name": "Invented Palace of Nowhere", "reason": "invented"},
                ]
            },
            "narrate": {
                "overview": "A gentle synthetic day.",
                "stops": [
                    {
                        "n": 1,
                        "why": "You like museums.",
                        "photo_tip": "Front steps.",
                        "sources": [1, 9],
                    },
                    {"n": 7, "why": "Not a stop in this plan."},
                ],
                "needs": [{"i": 1, "note": "Ask staff about vegetarian options."}],
            },
        },
        other=lambda: pytest.fail("A plan request must not enter the tool-choosing loop"),
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run, rows = run_live(service, db, "One synthetic museum day, I'm vegetarian, avoid crowds.")
    tools = [row.tool for row in rows]
    assert tools == [
        "understand_trip",
        "select_trip",
        "generate_or_optimize_itinerary",
        "narrate_trip",
    ], json.dumps(run.result)[:500]
    assert len(calls["gemini"]) == 3 and run.result["counters"]["llm_calls"] == 3
    picks = rows[1].result["data"]["picks"]
    assert [p["name"] for p in picks] == ["Synthetic Museum"]  # grounded by name
    # A name the catalogue does not hold is reported, never planned.
    assert rows[1].result["data"]["unverified"] == ["Invented Palace of Nowhere"]
    propose = calls["gemini"][1]
    assert "own knowledge" in json.dumps(propose)
    assert "then 3 alternates" in json.dumps(propose)  # one day: three alternates
    assert calls["geoapify"] == []  # meal breaks link to a map search instead
    narrative = rows[-1].result["data"]
    assert [s["n"] for s in narrative["stops"]] == [1]  # Unknown stop number dropped.
    assert narrative["stops"][0]["sources"] == [1]  # Uncited/unknown excerpt dropped.
    assert narrative["stops"][0]["photo_tip"] == "Front steps."
    statuses = {n["need"]: n["status"] for n in narrative["needs"]}
    assert statuses["vegetarian food"] == "partly"
    assert statuses["avoid crowds"] == "not_verifiable"
    assert [r["tool"] for r in run.result["results"]][0] == "understand_trip"
    from app.planning_contracts import SaveRequest
    from app.planning_service import PlanningService

    planner = PlanningService(service.tools.search)
    proposal_id = uuid.UUID(rows[2].result["data"]["proposal_id"])
    saved = planner.save(
        run.principal_id,
        SaveRequest(
            proposal_id=proposal_id, idempotency_key="save-life-of-plan", accept_provisional=True
        ),
    )
    reloaded = planner.load(run.principal_id, saved.id)
    assert reloaded.snapshot.presentation == saved.snapshot.presentation
    presentation = {entry.tool: entry.data for entry in reloaded.snapshot.presentation}
    assert presentation["narrate_trip"]["overview"] == "A gentle synthetic day."
    assert presentation["narrate_trip"]["stops"][0]["sources"] == [1]
    assert presentation["understand_trip"]["request"] == {"diet": ["vegetarian"], "cuisines": []}


def test_out_of_scope_request_ends_after_understanding(service, db):
    configure_live(service, db, "gemini", pipeline=True)
    handler, calls = scripted(
        {
            "understand": {
                "intent": "out_of_scope",
                "unsupported_places": ["Paris"],
                "interests": [],
                "must_see": [],
                "diet": [],
                "other_needs": [],
            }
        },
        other=lambda: pytest.fail("No further model call expected"),
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run, rows = run_live(service, db, "Three days in Paris")
    assert [row.tool for row in rows] == ["understand_trip"]
    needs = rows[0].result["data"]["needs"]
    assert {"need": "Paris", "status": "not_applied"}.items() <= next(
        n for n in needs if n["need"] == "Paris"
    ).items()
    assert len(calls["gemini"]) == 1


@pytest.mark.parametrize(
    ("message", "month_day", "fields", "status", "detail"),
    [
        (
            "I land at Heathrow at 16:00 and must return by 17:00 that day.",
            "12-20",
            {"airport_arrival_at": "16:00", "airport_return_by": "17:00"},
            "infeasible",
            "No sightseeing time",
        ),
        (
            "Use public transport only on Christmas Day and walk under 1 km.",
            "12-25",
            {"travel_mode": "transit", "max_walk_m_day": 999},
            "infeasible",
            "Christmas Day",
        ),
    ],
)
def test_hard_limits_block_live_planning_before_proposals(
    service, db, message, month_day, fields, status, detail
):
    configure_live(service, db, "gemini", pipeline=True)
    date_from = f"{datetime.now(UTC).year + 1}-{month_day}"
    handler, calls = scripted(
        {"understand": {"intent": "plan", "date_from": date_from, "days": 1, **fields}}
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run, rows = run_live(service, db, message)
    assert [row.tool for row in rows] == ["understand_trip"]
    assert len(calls["gemini"]) == 1
    data = rows[0].result["data"]
    assert data["planning_block"]["status"] == status
    assert detail in run.result["summary"]
    for name in ("max_walk_m_day", "max_walk_m_leg"):
        if name in fields:
            assert data["request"][name] == fields[name]


def test_free_day_keeps_a_zero_budget_until_user_changes_it():
    original = "Plan a free day around the Science Museum."
    assert backstop(request(), [original, "Make that Saturday."]).budget_pence == 0
    paid = request(budget_pence=2500)
    assert backstop(paid, [original, "Actually my budget is £25."]).budget_pence == 2500


def test_theme_change_is_not_a_saved_visit_edit():
    from app.itinerary_chat import name_key, parse_edit

    assert parse_edit("Drop the music theme and focus on architecture.") is None
    edit = parse_edit("Drop the British Museum.")
    assert edit is not None and name_key(edit.target) == "british museum"


def test_missing_required_place_offers_alternative_without_replacing_it(service, db, monkeypatch):
    configure_live(service, db, "gemini", pipeline=True)
    handler, calls = scripted(
        {
            "understand": {
                "intent": "plan",
                "interests": ["railway history"],
                "must_see": ["Missing Synthetic Depot"],
            }
        }
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    candidate = {
        "id": str(uuid.uuid4()),
        "name": "Synthetic Railway Museum",
        "latitude": 51.5,
        "longitude": -0.1,
        "category": "museum",
        "matches": ["railway history"],
        "about": "Synthetic railway history museum",
    }
    monkeypatch.setattr(
        service.trip, "retrieve", lambda *_: ([candidate], {"Missing Synthetic Depot": None})
    )
    run, rows = run_live(service, db, "Plan railway history with Missing Synthetic Depot.")
    assert [row.tool for row in rows] == ["understand_trip", "trip_planning_blocked"]
    assert rows[-1].result["data"]["planning_block"]["alternatives"] == [candidate["name"]]
    assert "Tell me which substitute to use" in run.result["summary"]
    assert len(calls["gemini"]) == 1


def test_walk_only_applies_numeric_cap_and_written_estimate_refusal():
    parsed = request(
        travel_mode="walk", max_walk_m_day=999, max_walk_m_leg=0, reject_travel_estimates=True
    )
    constraints, _ = TripPipeline(service=None).constraints(parsed, LONDON, True, {})
    assert constraints["mode"] == "walk"
    assert constraints["max_walk_m_day"] == 999
    assert constraints["max_walk_m_leg"] == 0
    assert constraints["allow_estimated_walking"] is False


def test_latest_explicit_corrections_override_prior_accessibility_party_and_date():
    parsed = request(accessibility="wheelchair", with_children=True, date_from="2027-01-05")
    corrected = backstop(
        parsed,
        [
            "My child uses a wheelchair.",
            "My child is no longer coming. I do not use a wheelchair. Move it to 2027-02-01.",
        ],
    )
    assert corrected.accessibility == "none"
    assert corrected.with_children is False
    assert corrected.date_from.isoformat() == "2027-02-01"


def test_question_intent_falls_back_to_the_tool_loop(service, db):
    configure_live(service, db, "gemini", pipeline=True)
    finish = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "role": "model",
                    "parts": [
                        {"functionCall": {"name": "finish", "args": {"result_indices": [0]}}}
                    ],
                },
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 100,
            "candidatesTokenCount": 10,
            "totalTokenCount": 110,
        },
    }
    handler, calls = scripted(
        {
            "understand": {
                "intent": "question",
                "interests": [],
                "must_see": [],
                "diet": [],
                "other_needs": [],
            }
        },
        other=lambda: finish,
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run, rows = run_live(service, db, "When was the synthetic museum founded?")
    assert len(calls["gemini"]) == 2  # understand, then one loop decision
    assert "responseJsonSchema" not in calls["gemini"][1]["generationConfig"]
    assert rows[0].tool == "understand_trip"
