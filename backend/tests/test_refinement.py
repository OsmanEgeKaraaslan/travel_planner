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

from app.agent import RunGuard
from app.agent_contracts import TurnInput
from app.agent_models import AgentRun, ToolExecution
from app.models import Destination
from app.planning import generate
from app.planning_facts import apply_receipts
from app.provider_http import ProviderFault
from app.refinement import food_choices, regenerate_choice, route_choices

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
    assert regenerate["arguments"]["create"]["candidate_ids"] == [
        c["id"] for c in plan["candidates"]
    ]


def test_food_choices_anchor_on_the_visit_before_each_meal():
    plan = snapshot()
    foods = food_choices(plan)
    assert len(foods) == 2
    choice, near = foods[0]
    assert choice["tool"] == "search_restaurants"
    assert (choice["arguments"]["latitude"], choice["arguments"]["longitude"]) == (
        51.5,
        -0.1 + 3 * 0.01,
    )
    assert near["near_place"] == "SYNTHETIC venue 3" and near["date"] == DAY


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
            200, json={"journeys": [{"duration": 25}, {"duration": 18}, {"duration": "x"}]}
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
    assert result.provider == "tfl" and result.status == "partial"
    legs = result.data["legs"]
    assert [(leg["from"], leg["duration_s"]["value"]) for leg in legs] == [(0, 18 * 60)]


def test_tfl_path_accepts_only_coordinates(service, db):
    configure_live(service, db, "tfl")
    run_id, _, _ = admit(service, db, mode="live")
    guard = RunGuard(service, run_id, True)
    for path in [(math.inf, 0.0, 51.0, 0.0), (91.0, 0.0, 51.0, 0.0), (51.0, 0.0)]:
        with pytest.raises(ProviderFault, match="UNSUPPORTED"):
            service.http.call(guard, "tfl", "tfl", path=path)
    with pytest.raises(ProviderFault, match="UNSUPPORTED"):
        service.http.call(guard, "tfl", "tfl")  # The template is never sent unformatted.


def test_live_plan_gets_food_near_meal_break_without_another_model_call(service, db):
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
    assert calls["geoapify"] == 1
    assert tools == ["generate_or_optimize_itinerary", "search_restaurants"]
    food = run.result["results"][-1]
    assert food["data"]["near"]["near_place"]
    assert food["data"]["suggestions"][0]["name"] == "SYNTHETIC cafe"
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
