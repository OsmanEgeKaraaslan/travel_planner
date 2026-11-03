"""Database/HTTP-boundary tests; provider responses are synthetic, never live."""

import json
import uuid

import httpx
import pytest
from agent_fixtures import admit, configure_live
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_search import catalogue as _search_catalogue

from app.agent_models import AgentRun
from app.config import Settings
from app.embedding_cache import EmbeddingCache
from app.main import create_app
from app.models import BudgetAccount
from app.search import QueryEncoder
from app.search_contracts import PlaceSearch
from app.telemetry import Telemetry
from app.telemetry_report import report

search_catalogue = _search_catalogue
pytestmark = pytest.mark.integration


def install_capture(service):
    records = []
    telemetry = Telemetry(sink=records.append, batch=False)
    for component in (service, service.tools, service.http, service.model, service.tools.search):
        component.telemetry = telemetry
    return telemetry, records


@pytest.mark.parametrize("usage", ["valid", "missing", "invalid", "oversized", "timeout"])
def test_reported_usage_is_separate_from_bounds_and_uncertain_exposure(service, db, usage):
    configure_live(service, db)
    telemetry, records = install_capture(service)

    def response(_):
        if usage == "timeout":
            raise httpx.ReadTimeout("PRIVATE provider error email@example.invalid")
        payload = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {"function": {"name": "finish", "arguments": '{"result_indices":[]}'}}
                        ]
                    }
                }
            ]
        }
        if usage != "missing":
            payload["usage"] = {
                "prompt_tokens": True
                if usage == "invalid"
                else (999999 if usage == "oversized" else 100),
                "completion_tokens": 10,
            }
        return httpx.Response(200, json=payload)

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    run_id, _, _ = admit(service, db, task="auto", mode="live")
    try:
        service.execute(run_id)
        with db() as session:
            run = session.get(AgentRun, run_id)
            observed = run.result["model_usage"]
            if usage == "valid":
                assert observed["reported_input_tokens"] == 100
                assert observed["reported_output_tokens"] == 10
                assert observed["complete"] is True and observed["unknown_calls"] == 0
                assert run.result["counters"]["input_token_upper_bound"] > 100
                assert run.result["counters"]["output_token_upper_bound"] == 1500
            else:
                assert observed["complete"] is False and observed["unknown_calls"] == 1
                assert observed["reported_input_tokens"] == observed["reported_output_tokens"] == 0
                if usage in {"invalid", "oversized"}:
                    assert observed["invalid_calls"] == 1
                money = list(
                    session.scalars(select(BudgetAccount).where(BudgetAccount.unit == "usd_micro"))
                )
                assert all(account.spent == 3000 and account.reserved == 0 for account in money)
            assert observed["http_attempted_calls"] == observed["dispatch_recorded_calls"] == 1
        model = next(r for r in records if r["name"] == "model.choose")
        assert model["attributes"]["usage_status"] == (
            {"valid": "reported", "missing": "missing", "timeout": "missing"}.get(usage, "invalid")
        )
        assert "PRIVATE" not in json.dumps(records) and "email@example.invalid" not in json.dumps(
            records
        )
        assert {
            "model.choose",
            "provider.call",
            "budget.settle",
            "budget.finish",
            "agent.persist",
            "agent.run",
        } <= {r["name"] for r in records}
    finally:
        telemetry.close()


def test_request_context_crosses_actual_agent_executor(service, db):
    telemetry, records = install_capture(service)
    run_id, _, _ = admit(service, db)
    request_id = str(uuid.uuid4())
    try:
        with telemetry.bind(request_id=request_id), telemetry.span("http.request"):
            service.launch(run_id)
        # Drain the real executor; close() may shut it down again safely.
        service.executor.shutdown(wait=True)
        run = next(r for r in records if r["name"] == "agent.run")
        http = next(r for r in records if r["name"] == "http.request")
        assert run["trace_id"] == http["trace_id"] and run["parent_span_id"] == http["span_id"]
        assert run["attributes"]["request_id"] == request_id
        assert run["attributes"]["run_id"] == str(run_id)
        selected = report((json.dumps(r) for r in records), run_id)
        assert selected["operations"]["agent.tool"]["count"] == 1
    finally:
        telemetry.close()


def test_http_spans_use_templates_and_ignore_user_trace_headers(db):
    settings = Settings(
        database_url=db.kw["bind"].url.render_as_string(hide_password=False),
        session_secret="synthetic-telemetry-" * 3,
        telemetry_enabled=False,
        _env_file=None,
    )
    app = create_app(settings)
    records = []
    # The middleware closes over this instance, so attach the capture processor to it.
    telemetry = app.state.telemetry
    capture = Telemetry(sink=records.append, batch=False)
    telemetry.provider = capture.provider
    capture.exporter.routes = telemetry.exporter.routes
    try:
        with TestClient(app) as client:
            response = client.get(
                "/missing/email@example.invalid?api_key=PRIVATE",
                headers={
                    "x-request-id": "PRIVATE",
                    "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01",
                },
            )
            assert response.status_code == 404
            assert uuid.UUID(response.headers["x-request-id"])
        row = next(r for r in records if r["name"] == "http.request")
        assert row["attributes"]["route"] == "unmatched"
        assert row["trace_id"] != "a" * 32
        assert "PRIVATE" not in json.dumps(records) and "email@example.invalid" not in json.dumps(
            records
        )
    finally:
        capture.close()


def test_warm_embedding_does_not_cache_results_or_current_source_permissions(db, search_catalogue):
    import threading
    from types import SimpleNamespace

    from app.knowledge import SourceRecord

    encoder = object.__new__(QueryEncoder)
    calls = []
    encoder.model = SimpleNamespace(
        encode=lambda texts: calls.append(texts) or [[1.0] + [0.0] * 383]
    )
    encoder.lock = threading.Lock()
    encoder.counter = SimpleNamespace(
        encode=lambda value: SimpleNamespace(ids=list(value.encode()))
    )
    encoder.cache = EmbeddingCache()
    search_catalogue.encoder = encoder
    request = PlaceSearch(query="synthetic")
    assert search_catalogue.search(request).results
    assert search_catalogue.search(request).results and len(calls) == 1
    with db.begin() as session:
        for source in session.scalars(select(SourceRecord)):
            source.permissions = {**source.permissions, "display": False}
    assert not search_catalogue.search(request).results and len(calls) == 1
