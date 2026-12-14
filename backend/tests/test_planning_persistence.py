"""Disposable PostgreSQL only; synthetic ingested catalogue and mocked external boundary."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from agent_fixtures import actor, admit
from fastapi.testclient import TestClient
from ingestion_fixtures import FixtureEncoder, FixtureSource, entity, page
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.agent_contracts import TurnInput
from app.agent_models import AgentRun
from app.ingestion.contracts import IngestionConfig
from app.ingestion.pipeline import Pipeline
from app.main import create_app
from app.models import Destination, Place, Principal
from app.planning_contracts import EditRequest, GenerateRequest, SaveRequest, TripConstraints
from app.planning_models import Itinerary, ItineraryVersion, PlanProposal
from app.planning_service import PlanError, PlanningService
from app.search import SearchService

pytestmark = pytest.mark.integration


@pytest.fixture
def planning_catalogue(db):
    cfg = IngestionConfig(user_agent="SyntheticPlanningTests/1.0 (offline fixtures)")
    source = FixtureSource(cfg)
    for number in range(1, 9):
        qid = f"Q{900000 + number}"
        name = f"Synthetic planning museum {number}"
        source.records[qid] = entity(qid, name, name)
        source.records[qid]["claims"]["P856"][0]["mainsnak"]["datavalue"]["value"] = (
            f"https://example.invalid/synthetic-{number}"
        )
        source.records[qid]["claims"]["P625"][0]["mainsnak"]["datavalue"]["value"]["longitude"] = (
            -0.12 + number * 0.001
        )
        source.pages[name] = page(name, 910000 + number)
    source.discover_places = lambda category, after="": (
        [f"Q{900000 + n}" for n in range(1, 9)] if category == "museum" else [],
        False,
    )
    Pipeline(db, cfg, source, FixtureEncoder()).execute()
    return SearchService(db, None)


def request(search, days=2):
    with search.sessions() as db:
        city = db.scalar(select(Destination.id).where(Destination.slug == "q84"))
    return GenerateRequest(
        constraints=TripConstraints(
            destination_id=city,
            date_from="2027-05-03",
            days=days,
            allow_estimated_walking=True,
        ),
        query="synthetic museum",
    )


def saved(service, owner, req):
    proposal = service.propose(owner, req)
    assert proposal.snapshot.report.status == "provisional"
    assert any(i.kind == "visit" for d in proposal.snapshot.days for i in d.items)
    payload = SaveRequest(
        proposal_id=proposal.id, idempotency_key=uuid.uuid4().hex, accept_provisional=True
    )
    return service.save(owner, payload), payload


def test_retrieve_plan_save_reload_idempotency_and_ownership(planning_catalogue, db):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    req = request(planning_catalogue)
    plan, payload = saved(service, owner, req)
    assert service.load(owner, plan.id) == plan
    assert service.save(owner, payload) == plan
    stranger, _ = actor(db)
    with pytest.raises(PlanError) as err:
        service.load(stranger, plan.id)
    assert err.value.status == 404
    with pytest.raises(PlanError) as err:
        service.save(stranger, payload)
    assert err.value.status == 404
    with db() as session:
        assert session.scalar(select(func.count()).select_from(ItineraryVersion)) == 1
    with pytest.raises(PlanError, match="IDEMPOTENCY_CONFLICT"):
        service.save(owner, payload.model_copy(update={"proposal_id": uuid.uuid4()}))


def test_provisional_requires_explicit_acceptance_and_rejects_client_facts(planning_catalogue, db):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    proposal = service.propose(owner, request(planning_catalogue))
    with pytest.raises(PlanError, match="PROVISIONAL_ACCEPTANCE_REQUIRED"):
        service.save(owner, SaveRequest(proposal_id=proposal.id, idempotency_key="test-no-consent"))
    with pytest.raises(ValueError):
        GenerateRequest.model_validate({**request(planning_catalogue).model_dump(), "routes": []})


def test_saved_replace_and_remove_preserve_unrelated_days_and_sources(planning_catalogue, db):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    before, _ = saved(service, owner, request(planning_catalogue))
    visited = {i.place_id for d in before.snapshot.days for i in d.items if i.place_id}
    with db() as session:
        replacement_id = session.scalar(select(Place.id).where(Place.id.not_in(visited)))
    assert replacement_id
    day = before.snapshot.days[0]
    target = [i for i in day.items if i.kind == "visit"][-1]
    changed = service.edit(
        owner,
        before.id,
        EditRequest(
            base_revision=1,
            action="replace",
            day_id=day.id,
            item_id=target.id,
            replacement_place_id=replacement_id,
            accept_provisional=True,
        ),
        "persisted-replacement",
    )
    assert changed.revision == 2
    assert changed.snapshot.days[1] == before.snapshot.days[1]
    new = next(i for i in changed.snapshot.days[0].items if i.place_id == replacement_id)
    assert new.sources and all(s.revision and s.licence and s.attribution for s in new.sources)
    removed = service.edit(
        owner,
        before.id,
        EditRequest(
            base_revision=2,
            action="remove",
            day_id=day.id,
            item_id=new.id,
            accept_provisional=True,
        ),
        "persisted-removal",
    )
    assert removed.revision == 3
    assert removed.snapshot.days[1] == before.snapshot.days[1]
    assert service.load(owner, before.id, 1) == before
    assert service.load(owner, before.id, 2) == changed


def test_two_concurrent_edits_one_revision_conflict_exact_other_day_preservation(
    planning_catalogue, db
):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    plan, _ = saved(service, owner, request(planning_catalogue))
    day = plan.snapshot.days[0]
    target = next(i for i in day.items if i.kind == "visit")
    edit = EditRequest(
        base_revision=1, action="lock", day_id=day.id, item_id=target.id, accept_provisional=True
    )

    def attempt(number):
        try:
            return service.edit(owner, plan.id, edit, f"concurrent-edit-{number}")
        except PlanError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(attempt, [1, 2]))
    assert sum(r == "REVISION_CONFLICT" for r in results) == 1
    latest = service.load(owner, plan.id)
    assert latest.revision == 2
    assert latest.snapshot.days[1] == plan.snapshot.days[1]
    assert service.load(owner, plan.id, 1) == plan
    assert latest.diff.changed_items[0].fields == ["locked"]
    winner = 1 if results[0] != "REVISION_CONFLICT" else 2
    assert service.edit(owner, plan.id, edit, f"concurrent-edit-{winner}") == latest


def test_revision_immutability_owner_fk_and_revoked_access(planning_catalogue, db):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    plan, _ = saved(service, owner, request(planning_catalogue))
    with pytest.raises(DBAPIError), db.begin() as session:
        session.execute(
            text("UPDATE itinerary_versions SET snapshot='{}' WHERE itinerary_id=:id"),
            {"id": plan.id},
        )
    for base in (None, 3):
        with pytest.raises(IntegrityError), db.begin() as session:
            session.add(
                ItineraryVersion(
                    itinerary_id=plan.id,
                    principal_id=owner,
                    revision=2,
                    base_revision=base,
                    save_key="invalid-revision-chain",
                    request_hash="b" * 64,
                    snapshot={},
                    diff=None,
                )
            )
            session.flush()
    stranger, _ = actor(db)
    with pytest.raises(IntegrityError), db.begin() as session:
        session.add(
            ItineraryVersion(
                itinerary_id=plan.id,
                principal_id=stranger,
                revision=2,
                base_revision=1,
                save_key="foreign-owner",
                request_hash="a" * 64,
                snapshot={},
                diff=None,
            )
        )
        session.flush()
    with db.begin() as session:
        session.get(Principal, owner).revoked_at = datetime.now(UTC)
    with pytest.raises(PlanError, match="UNAUTHENTICATED"):
        service.load(owner, plan.id)
    # Retained records are inaccessible; no new destructive retention behavior is added.
    with db() as session:
        assert session.get(Itinerary, plan.id) is not None


def test_unknown_city_expired_proposal_and_limits(planning_catalogue, db):
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    req = request(planning_catalogue)
    req.constraints.destination_id = uuid.uuid4()
    with pytest.raises(PlanError, match="DESTINATION_UNSUPPORTED"):
        service.propose(owner, req)
    proposal = service.propose(owner, request(planning_catalogue))
    with db.begin() as session:
        session.get(PlanProposal, proposal.id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(PlanError, match="PROPOSAL_EXPIRED"):
        service.save(
            owner,
            SaveRequest(
                proposal_id=proposal.id, idempotency_key="expired-proposal", accept_provisional=True
            ),
        )


def test_http_vertical_slice_csrf_conflict_and_public_contract(config, planning_catalogue):
    application = create_app(config)
    with TestClient(application, base_url=config.allowed_origin) as client:
        response = client.post("/api/v1/sessions", headers={"origin": config.allowed_origin})
        headers = {"origin": config.allowed_origin, "x-csrf-token": response.json()["csrf_token"]}
        payload = request(planning_catalogue).model_dump(mode="json")
        denied = client.post(
            "/api/v1/itinerary-proposals", json=payload, headers={"origin": config.allowed_origin}
        )
        assert denied.status_code == 403
        response = client.post("/api/v1/itinerary-proposals", json=payload, headers=headers)
        assert response.status_code == 201, response.text
        proposal = response.json()
        response = client.post(
            "/api/v1/itineraries",
            json={
                "proposal_id": proposal["id"],
                "idempotency_key": "http-create-trip",
                "accept_provisional": True,
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        plan = response.json()
        day = plan["snapshot"]["days"][0]
        target = next(i for i in day["items"] if i["kind"] == "visit")
        edit = {
            "base_revision": 1,
            "action": "lock",
            "day_id": day["id"],
            "item_id": target["id"],
            "accept_provisional": True,
        }
        path = f"/api/v1/itineraries/{plan['id']}"
        changed = client.post(
            path + "/edits", json=edit, headers={**headers, "idempotency-key": "http-edit-trip"}
        )
        assert changed.status_code == 200, changed.text
        conflict = client.post(
            path + "/edits", json=edit, headers={**headers, "idempotency-key": "http-stale-edit"}
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "REVISION_CONFLICT"
        assert client.get(path).json()["revision"] == 2
        assert client.get(path + "?revision=1").json() == plan
        specs = client.get("/openapi.json").json()
        assert "GenerateRequest" in specs["components"]["schemas"]
        caps = client.get("/api/v1/capabilities").json()
        assert caps["phase"] == 6 and caps["planning"] and not caps["live_ai"]
        client.cookies.clear()
        assert client.get(path).status_code == 401


def test_agent_planning_tools_use_run_owner_and_never_external(service, db):
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: pytest.fail("Planning must not dispatch an external call")
        )
    )
    payload = request(service.tools.search, days=1).model_dump(mode="json")
    run_id, owner, _ = admit(
        service,
        db,
        task="generate_or_optimize_itinerary",
        arguments={"action": "create", "create": payload},
    )
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        result = run.result["results"][0]
        assert result["status"] == "partial", result
        assert result["data"]["proposal_id"]
        assert run.result["counters"]["external_attempts"] == 0
        proposal = session.get(PlanProposal, uuid.UUID(result["data"]["proposal_id"]))
        assert proposal.principal_id == owner


def test_model_cannot_self_authorize_estimates_or_saving(service, db):
    from app.agent import RunGuard
    from app.agent_models import AgentRun

    owner, conversation = actor(db)
    run_id, _ = service.admit(
        owner,
        conversation,
        "explicit-local-task",
        TurnInput(
            message="Synthetic planner", task="search_places", arguments={"query": "synthetic"}
        ),
        "192.0.2.100",
    )
    # Simulate an auto-model action without spending/network; authority is the stored turn.
    with db.begin() as session:
        run = session.get(AgentRun, run_id)
        run.request = {**run.request, "task": "auto"}
    guard = RunGuard(service, run_id, False)
    result = service.tools.invoke(
        "generate_or_optimize_itinerary",
        {"action": "create", "create": request(service.tools.search).model_dump(mode="json")},
        guard,
    )
    assert result.code == "ESTIMATED_WALKING_CONSENT_REQUIRED"
    result = service.tools.invoke(
        "save_itinerary",
        {
            "proposal_id": str(uuid.uuid4()),
            "idempotency_key": "self-granted-save",
            "accept_provisional": True,
        },
        guard,
    )
    assert result.code == "PROVISIONAL_ACCEPTANCE_REQUIRED"


def test_live_run_finishes_on_first_itinerary_with_visits(service, db):
    import json as _json

    from agent_fixtures import configure_live

    configure_live(service, db, "gemini")
    create = request(service.tools.search, days=1).model_dump(mode="json")
    create["constraints"]["allow_estimated_walking"] = False  # no consent was given
    calls = []

    def handler(http_request):
        calls.append(http_request)
        if len(calls) > 1:
            pytest.fail("The server must finish without another model decision")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "role": "model",
                            "parts": [
                                {
                                    "functionCall": {
                                        "name": "generate_or_optimize_itinerary",
                                        "args": {"action": "create", "create": create},
                                    }
                                }
                            ],
                        },
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 100,
                    "candidatesTokenCount": 10,
                    "totalTokenCount": 110,
                },
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.result["counters"]["llm_calls"] == 1, _json.dumps(run.result)[:500]
        assert [r["tool"] for r in run.result["results"]] == ["generate_or_optimize_itinerary"]
        days = run.result["results"][0]["data"]["days"]
        assert any(item["kind"] == "visit" for day in days for item in day["items"])
        assert run.result.get("code") not in {"LLM_LIMIT", "REPEATED_ACTION"}


def test_interest_lists_are_searched_term_by_term():
    from app.planning_service import interest_terms

    assert interest_terms("landmarks, parks and views") == [
        "landmarks, parks and views",
        "landmarks",
        "parks",
        "views",
    ]
    assert interest_terms("cultural history") == ["cultural history"]
    assert len(interest_terms("a, bb, ccc, dddd, eeee, ffff, gggg")) <= 5
    assert "or" not in interest_terms("castles or churches")


def test_loose_interests_top_up_from_catalogue_categories(service, db):
    planning = PlanningService(service.tools.search)
    with db() as session:
        city = session.scalar(select(Destination.id).where(Destination.slug == "q84"))
        categories = set(session.scalars(select(Place.primary_category)))
    found = planning.candidates(city, [], "good pics for insta and cheap food")
    assert found, "an unmatched interest must still yield catalogue candidates"
    excluded = sorted(categories)[:1]
    kept = planning.candidates(city, [], "good pics for insta", excluded)
    assert all(c.category not in excluded for c in kept)


def test_ui_walking_consent_does_not_override_a_provider_only_plan(service, db):
    from app.agent import RunGuard

    owner, conversation = actor(db)
    run_id, _ = service.admit(
        owner,
        conversation,
        "consented-local-task",
        TurnInput(
            message="Synthetic planner",
            task="search_places",
            arguments={"query": "synthetic"},
            allow_estimated_walking=True,
        ),
        "192.0.2.101",
    )
    with db.begin() as session:
        run = session.get(AgentRun, run_id)
        run.request = {**run.request, "task": "auto"}
    create = request(service.tools.search).model_dump(mode="json")
    create["constraints"]["allow_estimated_walking"] = False
    result = service.tools.invoke(
        "generate_or_optimize_itinerary",
        {"action": "create", "create": create},
        RunGuard(service, run_id, False),
    )
    assert result.status in {"ok", "partial"}, result.code
    with db() as session:
        proposal = session.get(PlanProposal, uuid.UUID(result.data["proposal_id"]))
        assert proposal.snapshot["constraints"]["allow_estimated_walking"] is False


def test_catalogue_opening_hours_shape_the_plan(planning_catalogue, db):
    from zoneinfo import ZoneInfo

    from sqlalchemy import update

    retrieved = datetime.now(UTC).isoformat()
    with db.begin() as session:
        session.execute(
            update(Place).values(
                opening_hours={
                    "value": ["Mo 10:00-13:00; Tu-Su off"],
                    "sources": ["https://www.openstreetmap.org/way/1"],
                    "licence": "ODbL-1.0",
                    "attribution": "© OpenStreetMap contributors (ODbL)",
                    "retrieved_at": retrieved,
                }
            )
        )
    service = PlanningService(planning_catalogue)
    owner, _ = actor(db)
    snapshot = service.propose(owner, request(planning_catalogue, days=1)).snapshot  # a Monday
    assert {c.hours.evidence for c in snapshot.candidates} == {"provider_reported"}
    visits = [i for i in snapshot.days[0].items if i.kind == "visit"]
    assert visits
    london = ZoneInfo("Europe/London")
    for item in visits:
        assert item.start.astimezone(london).hour >= 10
        end = item.end.astimezone(london)
        assert (end.hour, end.minute) <= (13, 0)
