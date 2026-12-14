"""Server-chosen refinement, TfL transit legs and food near meal breaks (synthetic replies)."""

import json
import math
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from agent_fixtures import actor, admit, configure_live
from planning_fixtures import DESTINATION, candidate, constraints
from sqlalchemy import select

from app import refinement
from app.agent import RunGuard
from app.agent_contracts import JourneySegment, TurnInput
from app.agent_models import AgentRun, ToolExecution
from app.models import Destination
from app.planning import generate, validate
from app.planning_contracts import RouteFact
from app.planning_facts import apply_receipts
from app.provider_http import ProviderFault
from app.refinement import (
    area_groups,
    balance_groups,
    distinct,
    evening_group,
    fill_groups,
    regenerate_choice,
    route_choices,
    settle_groups,
    usual_minutes,
)

pytestmark = pytest.mark.integration

DAY = "2027-05-03"


def snapshot(mode="transit", visits=((1, 2, 3), (4,))):
    """A minimal stored proposal: visits per day, then a meal break."""
    candidates = [
        {"id": str(uuid.UUID(int=n)), "latitude": 51.5, "longitude": -0.1 + n * 0.01}
        for day in visits
        for n in day
    ]
    days = []
    for offset, numbers in enumerate(visits):
        when = (date.fromisoformat(DAY) + timedelta(days=offset)).isoformat()
        items = [
            {
                "kind": "visit",
                "place_id": str(uuid.UUID(int=n)),
                "name": f"SYNTHETIC venue {n}",
                "start": f"{when}T09:00:00+00:00",
                "end": f"{when}T10:00:00+00:00",
            }
            for n in numbers
        ]
        items.append(
            {
                "kind": "break",
                "name": "Unbooked meal break",
                "start": f"{when}T12:30:00+00:00",
                "end": f"{when}T13:15:00+00:00",
            }
        )
        days.append({"id": str(uuid.uuid4()), "date": when, "items": items})
    return {
        "constraints": {"mode": mode, "destination_id": str(DESTINATION)},
        "days": days,
        "candidates": candidates,
    }


def test_route_choices_cover_days_with_two_or_more_visits():
    plan = snapshot()
    choices = route_choices(plan, routable=True)
    assert len(choices) == 1  # Day two has a single visit: nothing to route.
    arguments = choices[0]["arguments"]
    assert arguments["mode"] == "transit" and len(arguments["points"]) == 3
    assert arguments["depart_at"] == plan["days"][0]["items"][0]["end"]
    assert route_choices(plan, routable=False) == []
    assert route_choices(snapshot(mode="drive"), routable=True) == []
    regenerate = regenerate_choice(plan)
    create = regenerate["arguments"]["create"]
    # Scheduled stops stay on their days so the fetched legs still apply.
    assert create["day_groups"] == [
        [str(uuid.UUID(int=n)) for n in (1, 2, 3)],
        [str(uuid.UUID(int=4))],
    ]
    assert create["candidate_ids"] == [i for g in create["day_groups"] for i in g]
    assert create["keep_order"] is True  # legs are directional pairs in this order


def test_transit_counts_continuous_walking_and_preserves_unknown_distance():
    stops = [candidate(1), candidate(2)]
    c = constraints(mode="transit", max_walk_m_leg=400, require_verified_walking=True)
    route = RouteFact(
        duration_s=900,
        evidence="provider_reported",
        citations=["https://tfl.gov.uk/"],
        segments=[
            JourneySegment(mode="walking", distance_m=200),
            JourneySegment(mode="tube", distance_m=2000),
            JourneySegment(mode="walking", distance_m=300),
        ],
    )
    matrix = {(str(a.id), str(b.id)): route for a, b in (stops, stops[::-1])}
    plan = generate(c.model_copy(update={"allow_estimated_walking": False}), stops, matrix)
    assert len(plan.days[0].legs) == 1
    assert plan.report.totals_by_day[str(c.date_from)].walk_m == 500
    leg = plan.days[0].legs[0]
    leg.segments = [JourneySegment(mode="walking", distance_m=250)] * 2
    assert "WALK_LEG_CAP" in {issue.code for issue in validate(plan).hard_violations}
    leg.segments = [JourneySegment(mode="walking")]
    report = validate(plan)
    assert report.status == "needs_clarification"
    assert "TRANSIT_WALKING_UNKNOWN" in {issue.code for issue in report.unknowns}


def test_route_choices_include_day_anchors_and_departures_after_breaks():
    plan = snapshot(visits=((1, 2),))
    day = plan["days"][0]
    day["items"][1]["end"] = f"{day['date']}T16:00:00+00:00"
    day["items"][0]["id"] = "first"
    day["items"][1]["id"] = "second"
    day["legs"] = [
        {"to_id": "first", "start": f"{day['date']}T09:00:00+00:00"},
        {"to_id": "second", "start": f"{day['date']}T13:15:00+00:00"},
    ]
    plan["constraints"]["first_day_origin"] = {"latitude": 51.47, "longitude": -0.45}
    plan["constraints"]["last_day_destination"] = {"latitude": 51.47, "longitude": -0.49}
    (choice,) = route_choices(plan, True)
    args = choice["arguments"]
    assert len(args["points"]) == 4
    assert [time[11:16] for time in args["leg_departures"]] == ["09:00", "13:15", "16:00"]


def test_transit_estimate_needs_consent_and_is_labelled():
    stops = [candidate(1), candidate(2)]
    allowed = generate(constraints(mode="transit"), stops, {})
    legs = [leg for day in allowed.days for leg in day.legs]
    assert legs and all(leg.evidence == "estimated" for leg in legs)
    assert all(leg.duration_s >= 600 for leg in legs)  # Access/wait time included.
    no_consent = constraints(mode="transit").model_copy(update={"allow_estimated_walking": False})
    denied = generate(no_consent, stops, {})
    assert sum(item.kind == "visit" for day in denied.days for item in day.items) <= len(
        denied.days
    )


def test_tfl_receipts_replace_transit_estimates():
    stops = [candidate(1), candidate(2)]
    receipt = {
        "status": "ok",
        "mode": "live",
        "provider": "tfl",
        "data": {
            "profile": "transit",
            "points": [{"latitude": s.latitude, "longitude": s.longitude} for s in stops],
            "legs": [
                {
                    "from": 0,
                    "to": 1,
                    "duration_s": {
                        "value": 720,
                        "evidence": "provider_reported",
                        "citations": [{"url": "https://tfl.gov.uk/"}],
                    },
                    "distance_m": {"value": None, "evidence": "unknown"},
                }
            ],
        },
    }
    matrix = apply_receipts(stops, constraints(mode="transit"), [receipt])
    fact = matrix[str(stops[0].id), str(stops[1].id)]
    assert fact.duration_s == 720 and fact.evidence == "provider_reported"
    assert fact.distance_m is None and not fact.unreachable


def test_tfl_legs_use_fixed_template_query_key_and_skip_missing(service, db):
    configure_live(service, db, "tfl")
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 2:
            return httpx.Response(404, json={"message": "No journey found"})
        return httpx.Response(
            200,
            json={
                "journeys": [
                    {"duration": 25},
                    {
                        "duration": 18,
                        "legs": [
                            {"mode": {"id": "walking"}, "distance": 175},
                            {
                                "mode": {"id": "tube"},
                                "distance": 3000,
                                "departureTime": "2027-05-03T10:40:00",
                            },
                        ],
                    },
                    {"duration": "x"},
                ]
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    points = [
        {"latitude": 51.5, "longitude": -0.12},
        {"latitude": 51.51, "longitude": -0.1},
        {"latitude": 51.52, "longitude": -0.09},
    ]
    args = {
        "points": points,
        "mode": "transit",
        "request": "legs",
        "depart_at": datetime(2027, 5, 3, 9, 30, tzinfo=UTC).isoformat(),
        "leg_departures": ["2027-05-03T09:30:00Z", "2027-05-03T13:00:00Z"],
        "step_free": True,
    }
    run_id, _, _ = admit(service, db, mode="live", task="calculate_routes", arguments=args)
    result = service.tools.invoke("calculate_routes", args, RunGuard(service, run_id, True))
    assert len(calls) == 2
    first = urlsplit(str(calls[0].url))
    assert first.netloc == "api.tfl.gov.uk"
    assert first.path == "/Journey/JourneyResults/51.500000,-0.120000/to/51.510000,-0.100000"
    query = parse_qs(first.query)
    assert query["app_key"] == ["synthetic-provider-key"]
    assert query["date"] == ["20270503"] and query["time"] == ["1030"]  # BST local time
    assert query["accessibilityPreference"] == ["StepFreeToVehicle"]
    assert parse_qs(urlsplit(str(calls[1].url)).query)["time"] == ["1400"]
    assert result.provider == "tfl" and result.status == "partial"
    legs = result.data["legs"]
    assert [(leg["from"], leg["duration_s"]["value"]) for leg in legs] == [(0, 18 * 60)]
    assert legs[0]["segments"][0]["distance_m"] == 175
    assert legs[0]["segments"][1]["departure_at"] == "2027-05-03T10:40:00+01:00"


def test_tfl_path_accepts_only_coordinates(service, db):
    configure_live(service, db, "tfl")
    run_id, _, _ = admit(service, db, mode="live")
    guard = RunGuard(service, run_id, True)
    for path in [(math.inf, 0.0, 51.0, 0.0), (91.0, 0.0, 51.0, 0.0), (51.0, 0.0)]:
        with pytest.raises(ProviderFault, match="UNSUPPORTED"):
            service.http.call(guard, "tfl", "tfl", path=path)
    with pytest.raises(ProviderFault, match="UNSUPPORTED"):
        service.http.call(guard, "tfl", "tfl")  # The template is never sent unformatted.


def test_live_plan_finishes_without_another_model_call_or_restaurant_search(service, db):
    configure_live(service, db, "gemini")
    configure_live(service, db, "geoapify")
    with db() as session:
        city = session.scalar(select(Destination.id).where(Destination.slug == "q84"))
    create = {
        "constraints": {
            "destination_id": str(city),
            "date_from": "2027-05-03",
            "days": 1,
            "allow_estimated_walking": False,
        },
        "query": "synthetic museum",
    }
    calls = {"gemini": 0, "geoapify": 0}

    def handler(request):
        host = urlsplit(str(request.url)).netloc
        if host == "generativelanguage.googleapis.com":
            calls["gemini"] += 1
            if calls["gemini"] > 1:
                pytest.fail("Refinement must not ask the model again")
            part = {
                "functionCall": {
                    "name": "generate_or_optimize_itinerary",
                    "args": {"action": "create", "create": create},
                }
            }
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"finishReason": "STOP", "content": {"role": "model", "parts": [part]}}
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 100,
                        "candidatesTokenCount": 10,
                        "totalTokenCount": 110,
                    },
                },
            )
        assert host == "api.geoapify.com"
        calls["geoapify"] += 1
        circle = parse_qs(urlsplit(str(request.url)).query)["filter"][0]
        lon, lat, _ = circle.removeprefix("circle:").split(",")
        return httpx.Response(
            200,
            json={
                "features": [
                    {
                        "geometry": {"coordinates": [float(lon), float(lat)]},
                        "properties": {"name": "SYNTHETIC cafe", "place_id": "syn-1"},
                    }
                ]
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    owner, conversation = actor(db)
    run_id, _ = service.admit(
        owner,
        conversation,
        "food-key",
        TurnInput(message="Synthetic day out", mode="live"),
        "192.0.2.20",
    )
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        tools = [r["tool"] for r in run.result["results"]]
        executed = list(
            session.scalars(
                select(ToolExecution.tool)
                .where(ToolExecution.run_id == run_id)
                .order_by(ToolExecution.logical_key)
            )
        )
    assert calls["gemini"] == 1, json.dumps(run.result)[:400]
    assert executed[0] == "generate_or_optimize_itinerary"
    # Meal breaks are time blocks only: the server no longer searches restaurants.
    assert calls["geoapify"] == 0
    assert tools == ["generate_or_optimize_itinerary"]
    assert run.result.get("code") is None


def test_slow_tfl_leg_is_skipped_without_stopping_the_run(service, db):
    configure_live(service, db, "tfl")
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow leg", request=request)
        return httpx.Response(200, json={"journeys": [{"duration": 12}]})

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    points = [
        {"latitude": 51.5, "longitude": -0.12},
        {"latitude": 51.51, "longitude": -0.1},
        {"latitude": 51.52, "longitude": -0.09},
    ]
    args = {"points": points, "mode": "transit", "request": "legs"}
    run_id, _, _ = admit(service, db, mode="live", task="calculate_routes", arguments=args)
    result = service.tools.invoke("calculate_routes", args, RunGuard(service, run_id, True))
    assert result.status == "partial" and result.code is None
    assert [leg["from"] for leg in result.data["legs"]] == [1]


def stop(name, lat, lon, popularity=20, category="monument"):
    return {
        "id": name,
        "latitude": lat,
        "longitude": lon,
        "popularity": popularity,
        "category": category,
    }


WESTMINSTER = [stop("abbey", 51.4993, -0.1273), stop("big-ben", 51.5007, -0.1246)]
GREENWICH = [stop("queens-house", 51.4810, -0.0036), stop("observatory", 51.4769, -0.0005)]


def test_area_groups_put_each_area_on_its_own_day():
    mixed = [WESTMINSTER[0], GREENWICH[0], WESTMINSTER[1], GREENWICH[1]]
    groups = area_groups(mixed, 2)
    assert sorted(map(sorted, groups)) == [
        ["abbey", "big-ben"],
        ["observatory", "queens-house"],
    ]
    assert groups[0][0] == "abbey"  # the first (most important) stop seeds day one


def test_area_groups_keep_close_stops_together_and_single_days_compact():
    assert area_groups(WESTMINSTER, 3) == [["abbey", "big-ben"]]  # one area only
    # A single day drops picks ~9 km from its first stop, unless they are must-sees.
    assert area_groups(WESTMINSTER + GREENWICH, 1) == [["abbey", "big-ben"]]
    assert area_groups(WESTMINSTER + GREENWICH, 1, must={"observatory"}) == [
        ["abbey", "big-ben", "observatory"]
    ]
    assert area_groups([], 2) == []


def test_area_groups_place_must_sees_before_capacity_runs_out():
    stops = [WESTMINSTER[0], *GREENWICH, stop("st-james", 51.5025, -0.1348), WESTMINSTER[1]]
    groups = area_groups(stops, 2, must={"big-ben"})
    assert any("big-ben" in g for g in groups)
    assert sum(len(g) for g in groups) == len(stops)


def test_area_groups_keep_neighbours_together_instead_of_balancing_sizes():
    # Real failure: equal-size days moved Green Park next to Kew Gardens.
    central = [
        stop("buckingham", 51.5014, -0.1419),
        stop("green-park", 51.5039, -0.1428),
        stop("st-james", 51.5025, -0.1348),
        stop("abbey", 51.4993, -0.1273),
    ]
    kew = stop("kew", 51.4787, -0.2956)
    groups = area_groups([central[0], kew, *central[1:]], 2)
    assert sorted(groups[0]) == sorted(s["id"] for s in central)
    assert groups[1] == ["kew"]


def test_area_groups_drop_far_outliers_but_keep_must_sees():
    central = [stop("buckingham", 51.5014, -0.1419), stop("abbey", 51.4993, -0.1273)]
    east = [stop("tower", 51.5081, -0.0759), stop("tower-bridge", 51.5055, -0.0754)]
    far = stop("kew", 51.4787, -0.2956)
    groups = area_groups([*central, *east, far], 2)
    assert "kew" not in {i for g in groups for i in g}
    kept = area_groups([*central, *east, far], 2, must={"kew"})
    assert "kew" in {i for g in kept for i in g}


def test_fill_groups_tops_up_thin_days_with_nearby_candidates():
    pool = [
        stop("tower", 51.5081, -0.0759),
        stop("tower-bridge", 51.5055, -0.0754),
        stop("monument", 51.5101, -0.0860),
        stop("kew", 51.4787, -0.2956),
        stop("abbey", 51.4993, -0.1273),
    ]
    filled = fill_groups([["abbey"], ["tower"]], pool, per_day=3, avoid={"monument"})
    assert filled[1][:2] == ["tower", "tower-bridge"]  # nearest first
    assert "monument" not in filled[1]  # avoided ids are never added
    assert all("kew" not in g for g in filled)  # too far from either day
    assert len({i for g in filled for i in g}) == sum(len(g) for g in filled)


def test_lone_far_stop_is_dropped_and_the_busy_area_split_across_days():
    central = [
        stop("buckingham", 51.5014, -0.1419),
        stop("big-ben", 51.5007, -0.1246),
        stop("whitehall", 51.5045, -0.1257),
        stop("banqueting", 51.5043, -0.1261),
        stop("st-pauls", 51.5138, -0.0984),
    ]
    greenwich = stop("greenwich-hospital", 51.4828, -0.0055)  # a low-priority pick
    groups = area_groups([*central, greenwich], 2)
    assert len(groups) == 2  # the busy central area is split so both days are used
    assert "greenwich-hospital" not in {i for g in groups for i in g}
    where = {s["id"]: (s["latitude"], s["longitude"]) for s in central}
    for group in groups:
        assert max(refinement._metres(where[a], where[b]) for a in group for b in group) < 3000


def test_regeneration_keeps_estimated_visit_minutes():
    plan = snapshot()
    plan["candidates"][0]["duration_minutes"] = 20
    create = regenerate_choice(plan)["arguments"]["create"]
    assert create["visit_minutes"] == {plan["candidates"][0]["id"]: 20}


CENTRAL = [
    stop("buckingham", 51.5014, -0.1419),
    stop("big-ben", 51.5007, -0.1246),
    stop("whitehall", 51.5045, -0.1257),
    stop("banqueting", 51.5043, -0.1261),
    stop("st-pauls", 51.5138, -0.0984),
    stop("monument", 51.5101, -0.0860),
]
ROMFORD = stop("romford-market", 51.5772, 0.1822)


def test_settle_dissolves_a_lone_far_day_and_splits_the_busy_area():
    groups = [[s["id"] for s in CENTRAL[:5]], ["romford-market"]]
    settled = settle_groups(groups, [*CENTRAL, ROMFORD], per_day=4, days=2)
    assert len(settled) == 2
    assert "romford-market" not in {i for g in settled for i in g}
    assert all(len(g) >= 2 for g in settled)


def test_settle_keeps_a_lone_must_see_day():
    groups = [[s["id"] for s in CENTRAL[:5]], ["romford-market"]]
    settled = settle_groups(groups, [*CENTRAL, ROMFORD], 4, 2, must={"romford-market"})
    assert ["romford-market"] in settled


def test_transit_legs_stop_when_the_run_needs_its_remaining_time(service, db):
    import time

    configure_live(service, db, "tfl")
    calls = []
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                calls.append(request) or httpx.Response(200, json={"journeys": [{"duration": 12}]})
            )
        )
    )
    points = [
        {"latitude": 51.5, "longitude": -0.12},
        {"latitude": 51.51, "longitude": -0.1},
        {"latitude": 51.52, "longitude": -0.09},
    ]
    args = {"points": points, "mode": "transit", "request": "legs"}
    run_id, _, _ = admit(service, db, mode="live", task="calculate_routes", arguments=args)
    guard = RunGuard(service, run_id, True)
    guard.until = time.monotonic() + 20  # less than the reserve for later steps
    result = service.tools.invoke("calculate_routes", args, guard)
    assert calls == [] and result.status == "partial" and result.data["legs"] == []


def named(name, lat, lon):
    return {"id": name, "name": name, "latitude": lat, "longitude": lon, "popularity": 50}


def test_parts_of_one_site_are_one_visit():
    tower = named("Tower of London", 51.5081, -0.0759)
    white = named("White Tower", 51.5081, -0.0762)  # inside the Tower, ~20 m away
    palace = named("Buckingham Palace", 51.5014, -0.1419)
    garden = named("Buckingham Palace Garden", 51.4995, -0.1460)  # ~350 m, same name
    bridge = named("Tower Bridge", 51.5055, -0.0754)
    kept = distinct([tower, white, palace, garden, bridge])
    assert [s["id"] for s in kept] == ["Tower of London", "Buckingham Palace", "Tower Bridge"]
    assert len(distinct([tower, white], must={"White Tower"})) == 2  # must-sees stay
    filled = fill_groups([["Tower of London"]], [tower, white, bridge], per_day=3)
    assert filled == [["Tower of London", "Tower Bridge"]]


def test_a_district_name_does_not_hide_the_places_named_after_it():
    district = {**named("Wimbledon", 51.4235, -0.2171), "category": "neighborhood"}
    museum = {**named("Wimbledon Lawn Tennis Museum", 51.4343, -0.2149), "category": "museum"}
    common = {**named("Wimbledon Common", 51.4340, -0.2350), "category": "park"}
    kept = distinct([district, museum, common])
    assert [s["id"] for s in kept] == [
        "Wimbledon",
        "Wimbledon Lawn Tennis Museum",
        "Wimbledon Common",
    ]
    twice = {**named("Wimbledon", 51.4236, -0.2172), "category": "neighborhood"}
    assert len(distinct([district, twice])) == 1  # the same district twice is one visit


def test_fill_prefers_well_known_places_and_skips_weak_spares():
    pool = [
        stop("tower", 51.5081, -0.0759),
        stop("office-block", 51.5083, -0.0765, popularity=3),  # nearest, little known
        stop("district", 51.5090, -0.0770, popularity=40, category="neighborhood"),
        stop("monument", 51.5101, -0.0860, popularity=20),
        stop("tower-bridge", 51.5055, -0.0754, popularity=90),
        stop("far-famous", 51.5300, -0.0759, popularity=99),  # 2.4 km away
    ]
    filled = fill_groups([["tower"]], pool, per_day=3)
    assert filled == [["tower", "tower-bridge", "monument"]]


def test_evening_days_top_up_with_sights_seen_from_outside_first():
    pool = [
        stop("tower", 51.5081, -0.0759),
        stop("museum", 51.5110, -0.0800, popularity=90, category="museum"),
        stop("bridge", 51.5055, -0.0754, popularity=30, category="bridge"),
    ]
    assert fill_groups([["tower"]], pool, per_day=2) == [["tower", "museum"]]
    evening = fill_groups([["tower"]], pool, per_day=2, prefer=frozenset({"bridge"}))
    assert evening == [["tower", "bridge"]]


def test_days_keep_three_long_indoor_visits_and_evening_sights():
    pool = [
        stop("bm", 51.5194, -0.1270, category="museum"),
        stop("library", 51.5300, -0.1276, category="museum"),
        stop("gallery", 51.5089, -0.1283, category="museum"),
        stop("museum4", 51.5180, -0.1250, category="museum"),
        stop("museum5", 51.5170, -0.1240, category="museum"),
        stop("square", 51.5120, -0.1230, popularity=60, category="square"),
        stop("bridge", 51.5080, -0.1180, popularity=50, category="bridge"),
        stop("far-bridge", 51.4700, -0.0500, popularity=99, category="bridge"),
    ]
    group = [["bm", "library", "gallery", "museum4", "museum5"]]
    outdoor = frozenset({"square", "bridge"})
    day = balance_groups(group, pool, 6, outdoor, 0)
    assert day == [["bm", "library", "gallery"]]  # about three long visits fit a day
    late = balance_groups(group, pool, 6, outdoor, 2)
    assert late == [["bm", "library", "gallery", "square", "bridge"]]  # far one skipped
    must = balance_groups(group, pool, 6, outdoor, 0, must={"museum5"})
    assert must == [["bm", "library", "gallery", "museum5"]]
    tight = balance_groups([["bm", "library", "gallery"]], pool, 3, outdoor, 2)
    assert tight == [["bm", "square", "bridge"]]  # the last long visits give way


def test_a_single_day_centres_on_the_densest_picks_not_the_first():
    picks = [
        stop("richmond", 51.4613, -0.3037),
        stop("abbey", 51.4993, -0.1273),
        stop("big-ben", 51.5007, -0.1246),
        stop("gallery", 51.5089, -0.1283),
    ]
    assert area_groups(picks, 1) == [["abbey", "big-ben", "gallery"]]


def test_thin_days_are_topped_up_until_their_time_is_filled():
    pool = [
        stop("park", 51.4200, -0.0700, category="park"),
        stop("dinos", 51.4210, -0.0690, category="monument"),
        stop("near", 51.4300, -0.0600, popularity=40, category="museum"),
        stop("further", 51.4450, -0.0500, popularity=30, category="church"),
        stop("too-far", 51.5100, -0.0700, popularity=99, category="museum"),
    ]
    filled = balance_groups([["park", "dinos"]], pool, 6, frozenset(), 0, capacity=360)
    assert filled == [["park", "dinos", "near", "further"]]  # 2 km, then 4 km; not 10 km
    full = balance_groups([["park", "dinos"]], pool, 6, frozenset(), 0, capacity=60)
    assert full == [["park", "dinos"]]  # already enough for a short day


def test_paid_attractions_fill_days_only_when_they_match_an_interest():
    # Scenario runs: theatre buildings "if time allows" for visitors who never
    # mentioned shows.
    pool = [
        stop("park", 51.4200, -0.0700, category="park"),
        stop("wheel", 51.4240, -0.0700, popularity=99, category="theatre"),
        stop("theatre", 51.4200, -0.0640, popularity=99, category="theatre"),
        stop("church", 51.4170, -0.0660, popularity=10, category="church"),
    ]
    filled = balance_groups([["park"]], pool, 6, frozenset(), 0, capacity=600)
    assert filled == [["park", "church"]]
    pool[1]["matches"] = ["views"]
    filled = balance_groups([["park"]], pool, 6, frozenset(), 0, capacity=600)
    assert filled == [["park", "wheel", "church"]]


def test_an_arrival_evening_gets_its_own_outdoor_stops():
    pool = [
        stop("tower", 51.5081, -0.0759, category="museum"),
        stop("tower-bridge", 51.5055, -0.0754, popularity=90, category="bridge"),
        stop("london-bridge", 51.5079, -0.0877, popularity=40, category="bridge"),
        stop("far-square", 51.4700, -0.3000, popularity=80, category="square"),
    ]
    evening = evening_group(pool, [["tower"]], frozenset({"bridge", "square"}))
    assert evening == ["tower-bridge", "london-bridge"]  # the far square is not nearby
    assert evening_group(pool, [["tower"]], frozenset({"palace"})) == []


def test_transit_legs_are_shared_between_routed_days():
    def day(n):
        return {
            "id": f"d{n}",
            "date": f"2026-12-1{n}",
            "items": [
                {"kind": "visit", "place_id": f"p{n}{k}", "end": "2026-12-10T10:00:00Z"}
                for k in range(6)
            ],
        }

    def plan(days):
        return {
            "constraints": {"mode": "transit"},
            "days": [day(n) for n in range(days)],
            "candidates": [
                {"id": f"p{n}{k}", "latitude": 51.5, "longitude": -0.1 + k / 100}
                for n in range(days)
                for k in range(6)
            ],
        }

    # Twelve TfL requests per run: 5 legs a day for one or two days, 4 for three.
    assert [len(c["arguments"]["points"]) for c in route_choices(plan(1), True)] == [6]
    assert [len(c["arguments"]["points"]) for c in route_choices(plan(2), True)] == [6, 6]
    assert [len(c["arguments"]["points"]) for c in route_choices(plan(3), True)] == [5, 5, 5]


def test_little_known_museums_get_a_shorter_visit_estimate():
    assert usual_minutes({"category": "museum", "popularity": 4}) == 60
    assert usual_minutes({"category": "museum", "popularity": 40}) is None
    assert usual_minutes({"category": "park", "popularity": 1}) is None
