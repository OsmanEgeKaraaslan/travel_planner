"""Real PostgreSQL ownership/checkpoint tests; all provider traffic is mocked."""

import json
import time

import httpx
import pytest
from agent_fixtures import actor, admit, configure_live
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.agent import TERMINAL, AgentError
from app.agent_contracts import TurnInput
from app.agent_models import AgentRun, Message, RunEvent, ToolExecution
from app.checkpoints import JsonOnly, saver
from app.main import create_app
from app.models import BudgetAccount, Dispatch

pytestmark = pytest.mark.integration


def test_local_run_checkpoints_citations_and_no_external_calls(service, db):
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected external call"))
    )
    run_id, owner, conversation = admit(service, db)
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "completed"
        assert run.result["counters"]["external_attempts"] == 0
        assert run.result["results"][0]["data"]["results"][0]["evidence"][0]["citations"]
        assert session.scalar(select(func.count()).select_from(Message)) == 2
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0
    with saver(service.settings.database_url) as checkpoint:
        state = checkpoint.get_tuple({"configurable": {"thread_id": str(run_id)}})
        assert state and state.checkpoint["channel_values"]["receipts"] == ["tool:0"]
    assert service.tools.capabilities()["generate_or_optimize_itinerary"] == "local"


def test_idempotency_conflict_and_foreign_conversation(service, db):
    owner, conversation = actor(db)
    payload = TurnInput(
        message="Synthetic message", task="search_destinations", arguments={"query": "synthetic"}
    )
    first = service.admit(owner, conversation, "stable-key", payload, "192.0.2.1")
    assert service.admit(owner, conversation, "stable-key", payload, "192.0.2.1") == (
        first[0],
        False,
    )
    with pytest.raises(AgentError) as error:
        service.admit(
            owner,
            conversation,
            "stable-key",
            payload.model_copy(update={"message": "changed"}),
            "192.0.2.1",
        )
    assert error.value.status == 409
    stranger, _ = actor(db)
    with pytest.raises(AgentError) as error:
        service.admit(stranger, conversation, "foreign-key", payload, "198.51.100.1")
    assert error.value.status == 404


def test_cancel_and_restart_never_replay(service, db):
    run_id, _, _ = admit(service, db)
    with db.begin() as session:
        session.get(AgentRun, run_id).cancel_requested = True
    service.execute(run_id)
    with db() as session:
        assert session.get(AgentRun, run_id).status == "cancelled"
    queued, _, _ = admit(service, db)
    assert service.recover() == 1
    service.execute(queued)
    with db() as session:
        assert session.get(AgentRun, queued).status == "interrupted"


def test_scripted_selective_live_model_is_metered(service, db):
    configure_live(service, db)
    calls = []

    def response(request):
        body = json.loads(request.content)
        assert body["model"] == "mistral-small-2603" and body["reasoning_effort"] == "none"
        calls.append(body)
        choice = (
            {
                "name": "select_tool",
                "arguments": json.dumps(
                    {"tool": "search_destinations", "arguments": {"query": "synthetic"}}
                ),
            }
            if len(calls) == 1
            else {"name": "finish", "arguments": json.dumps({"result_indices": [0]})}
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"tool_calls": [{"function": choice}]}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    run_id, _, _ = admit(service, db, task="auto", arguments={}, mode="live")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "completed"
        assert len(calls) == 2
        assert [r.tool for r in session.scalars(select(ToolExecution))] == ["search_destinations"]
        accounts = list(session.scalars(select(BudgetAccount)))
        assert all(a.reserved == 0 and a.spent <= a.cap for a in accounts)
        assert all(a.spent > 0 for a in accounts if a.unit == "usd_micro")
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 2


def test_live_disabled_and_missing_credentials_no_calls(service, db):
    owner, conversation = actor(db)
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected external call"))
    )
    with pytest.raises(AgentError) as error:
        service.admit(
            owner, conversation, "not-live", TurnInput(message="hello", mode="live"), "192.0.2.1"
        )
    assert error.value.code == "LIVE_DISABLED"
    with db() as session:
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0


def test_safe_checkpoint_serializer_rejects_objects():
    serde = JsonOnly()
    assert serde.loads_typed(serde.dumps_typed({"safe": [1, "text"]})) == {"safe": [1, "text"]}
    with pytest.raises(ValueError):
        serde.loads_typed(("pickle", b"hostile"))
    with pytest.raises(TypeError):
        serde.dumps_typed(object())


def test_authenticated_run_poll_stream_and_cross_owner(config, catalogue, db):
    app = create_app(config)
    app.state.agent.tools.search = catalogue
    with TestClient(app, base_url="https://travel.test") as client:
        session = client.post("/api/v1/sessions", headers={"origin": "https://travel.test"}).json()
        headers = {"origin": "https://travel.test", "x-csrf-token": session["csrf_token"]}
        conversation = client.post(
            "/api/v1/conversations", headers=headers, json={"title": "Synthetic chat"}
        ).json()["id"]
        payload = {
            "message": "Synthetic destination discovery",
            "task": "search_destinations",
            "arguments": {"query": "synthetic"},
        }
        posted = client.post(
            f"/api/v1/conversations/{conversation}/messages",
            headers={**headers, "Idempotency-Key": "http-test"},
            json=payload,
        )
        assert posted.status_code == 202
        run_url = posted.json()["status_url"]
        for _ in range(100):
            view = client.get(run_url).json()
            if view["status"] in TERMINAL:
                break
            time.sleep(0.02)
        assert view["status"] == "completed"
        history = client.get(f"/api/v1/conversations/{conversation}").json()
        assert all(message["run_id"] == view["id"] for message in history["messages"])
        replay = client.post(
            f"/api/v1/conversations/{conversation}/messages",
            headers={**headers, "Idempotency-Key": "http-test"},
            json=payload,
        )
        assert replay.json()["replayed"] and replay.json()["run_id"] == view["id"]
        events = client.get(posted.json()["events_url"])
        assert "event: completed" in events.text
        assert "data:" in events.text
        assert (
            client.get(posted.json()["events_url"], headers={"Last-Event-ID": "bad"}).status_code
            == 422
        )
        assert client.get("/api/v1/quota").json()["live_enabled"] is False
        client.cookies.clear()
        client.post("/api/v1/sessions", headers={"origin": "https://travel.test"})
        assert client.get(run_url).status_code == 404
        assert client.get(posted.json()["events_url"]).status_code == 404
        assert client.get(f"/api/v1/conversations/{conversation}").status_code == 404


def test_global_principal_and_network_admission_are_durable(service, db):
    first, owner, conversation = admit(service, db, address="192.0.2.1")
    other, chat = actor(db)
    payload = TurnInput(
        message="Synthetic interest", task="search_destinations", arguments={"query": "synthetic"}
    )
    with pytest.raises(AgentError) as error:
        service.admit(other, chat, "same-network", payload, "192.0.2.99")
    assert error.value.code == "CONCURRENCY_LIMIT"
    second, _ = service.admit(other, chat, "different-network", payload, "198.51.100.1")
    third, third_chat = actor(db)
    with pytest.raises(AgentError) as error:
        service.admit(third, third_chat, "global-cap", payload, "203.0.113.1")
    assert error.value.code == "CONCURRENCY_LIMIT"
    service.execute(first)
    service.execute(second)


def test_expired_run_executes_no_tools(service, db):
    run_id, _, _ = admit(service, db)
    from datetime import UTC, datetime, timedelta

    with db.begin() as session:
        session.get(AgentRun, run_id).deadline = datetime.now(UTC) - timedelta(seconds=1)
    service.execute(run_id)
    with db() as session:
        assert session.get(AgentRun, run_id).result["code"] == "TIMEOUT"
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 0


def test_repeated_model_actions_hit_run_and_tool_caps(service, db):
    configure_live(service, db)
    calls = []

    def response(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "select_tool",
                                        "arguments": json.dumps(
                                            {
                                                "tool": "search_destinations",
                                                "arguments": {"query": "synthetic"},
                                            }
                                        ),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    run_id, _, _ = admit(service, db, task="auto", mode="live")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "partial" and len(calls) <= 4
        assert run.result["counters"]["steps"] <= 12
        assert run.result["counters"]["input_token_upper_bound"] <= 24000
        assert run.result["counters"]["output_token_upper_bound"] <= 6000
        assert run.result["code"] in {"LLM_LIMIT", "TOKEN_LIMIT"}
        assert any(t.result["code"] == "TOOL_LIMIT" for t in session.scalars(select(ToolExecution)))


def test_terminal_state_and_sse_event_commit_together(service, db):
    from sqlalchemy import event

    run_id, _, _ = admit(service, db)
    checked = []

    def committed(session):
        with db() as observer:
            run = observer.get(AgentRun, run_id)
            if run and run.status == "completed":
                assert (
                    observer.scalar(
                        select(RunEvent.id).where(
                            RunEvent.run_id == run_id, RunEvent.kind == "completed"
                        )
                    )
                    is not None
                )
                checked.append(True)

    event.listen(service.sessions, "after_commit", committed)
    try:
        service.execute(run_id)
    finally:
        event.remove(service.sessions, "after_commit", committed)
    assert checked
