"""Understand -> retrieve -> select -> plan -> narrate with synthetic model replies only."""

import json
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
from app.trip_pipeline import TripPipeline, backstop, interest_categories, mention_words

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


def test_shopping_is_reported_and_mapped_to_markets():
    assert interest_categories(["shopping"]) == ["market"]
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


def test_transit_by_default_and_walking_only_when_the_user_wants_it():
    pipeline = TripPipeline(service=None)
    low, _ = pipeline.constraints(request(walking="low", days=2), LONDON, True, {})
    normal, _ = pipeline.constraints(request(days=2), LONDON, True, {})
    keen, _ = pipeline.constraints(request(walking="keen", days=2), LONDON, True, {})
    assert (low["mode"], low["max_walk_m_leg"]) == ("transit", 800)
    assert (normal["mode"], normal["max_walk_m_leg"]) == ("transit", 2000)
    assert (keen["mode"], keen["max_walk_m_leg"]) == ("walk", 2000)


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
                    {"n": 1, "reason": "Matches your museum interest."},
                    {"n": 42, "reason": "invented"},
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
        "search_restaurants",
        "narrate_trip",
    ], json.dumps(run.result)[:500]
    assert len(calls["gemini"]) == 3 and run.result["counters"]["llm_calls"] == 3
    picks = rows[1].result["data"]["picks"]
    assert len(picks) == 1  # The invented candidate number was discarded.
    food = parse_qs(urlsplit(str(calls["geoapify"][0].url)).query)
    assert food["conditions"] == ["vegetarian"]
    assert food["categories"] == ["catering"]  # diet-tagged places are often cafes
    assert float(food["filter"][0].rsplit(",", 1)[1]) == 1500  # filtered tags are sparse
    suggestion = rows[3].result["data"]["suggestions"][0]
    assert suggestion["tags"] == ["vegetarian", "wheelchair"]
    narrative = rows[-1].result["data"]
    assert [s["n"] for s in narrative["stops"]] == [1]  # Unknown stop number dropped.
    assert narrative["stops"][0]["sources"] == [1]  # Uncited/unknown excerpt dropped.
    assert narrative["stops"][0]["photo_tip"] == "Front steps."
    statuses = {n["need"]: n["status"] for n in narrative["needs"]}
    assert statuses["vegetarian food"] == "partly"
    assert statuses["avoid crowds"] == "not_verifiable"
    assert [r["tool"] for r in run.result["results"]][0] == "understand_trip"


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


def test_long_server_queue_finishes_within_the_graph_backstop(service, db, monkeypatch):
    # A three-day plan queues routes, a regeneration and food per day; the graph's
    # recursion backstop must not end such a run as EXECUTION_FAILED.
    import app.agent as agent_module

    configure_live(service, db, "gemini", pipeline=True)
    configure_live(service, db, "geoapify", pipeline=True)

    def many_foods(snapshot, diet=None, wheelchair=False, cuisines=None):
        near = {"date": "2027-05-03", "day_id": "d", "near_place": "x", "meal_start": "12:30"}
        return [
            (
                {
                    "tool": "search_restaurants",
                    "arguments": {"latitude": 51.5, "longitude": -0.12 + i / 1000, "km": 0.8},
                },
                near,
            )
            for i in range(7)
        ]

    monkeypatch.setattr(agent_module, "food_choices", many_foods)
    from app import agent_tools

    monkeypatch.setitem(agent_tools.CAPS, "search_restaurants", 7)
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    handler, _ = scripted(
        {
            "understand": {
                "intent": "plan",
                "date_from": tomorrow,
                "days": 1,
                "interests": ["synthetic museum"],
                "must_see": [],
                "diet": [],
                "other_needs": [],
            },
            "select": {"stops": [{"n": 1, "reason": "museum"}]},
            "narrate": {"overview": "ok", "stops": [], "needs": []},
        }
    )
    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run, rows = run_live(service, db, "One synthetic day")
    assert run.status != "failed", run.result.get("code")
    tools = [r.tool for r in sorted(rows, key=lambda r: int(r.logical_key.split(":")[1]))]
    assert tools.count("search_restaurants") == 7 and len(tools) == 11
    # More than ten receipts: result indices must still point at the right receipts.
    published = [r["tool"] for r in run.result["results"]]
    assert published[-1] == "narrate_trip" and published[0] == "understand_trip"


def test_one_slow_food_request_does_not_end_the_run(service, db):
    configure_live(service, db, "gemini", pipeline=True)
    configure_live(service, db, "geoapify", pipeline=True)
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    handler, _ = scripted(
        {
            "understand": {
                "intent": "plan",
                "date_from": tomorrow,
                "days": 1,
                "interests": ["synthetic museum"],
                "must_see": [],
                "diet": [],
                "other_needs": [],
            },
            "select": {"stops": [{"n": 1, "reason": "museum"}]},
            "narrate": {"overview": "ok", "stops": [], "needs": []},
        }
    )

    def slow_food(request):
        if request.url.host == "api.geoapify.com":
            raise httpx.ReadTimeout("slow", request=request)
        return handler(request)

    service.http.client = httpx.Client(transport=httpx.MockTransport(slow_food))
    run, rows = run_live(service, db, "One synthetic day")
    assert run.result.get("code") is None, run.result.get("code")
    assert [r.tool for r in rows][-1] == "narrate_trip"
