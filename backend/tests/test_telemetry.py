import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from opentelemetry.trace import Status, StatusCode

from app.telemetry import DISABLED, Telemetry, safe_attributes


def test_allowlist_drops_content_secrets_events_and_exception_details(monkeypatch):
    records = []
    marker = "PRIVATE-email@example.invalid-secret-address-123"
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "private=" + marker)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://example.invalid/" + marker)
    telemetry = Telemetry(sink=records.append, batch=False)
    request, run = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        with telemetry.bind(request_id=request, run_id=run):
            try:
                with telemetry.span(
                    "model.choose", model="mistral-small-2603", query=marker
                ) as span:
                    span.span.set_attribute("prompt", marker)
                    span.span.add_event(marker, {"response": marker})
                    span.span.set_status(Status(StatusCode.ERROR, marker))
                    raise ValueError(marker)
            except ValueError:
                pass
        assert len(records) == 1 and records[0]["error"]
        assert marker not in json.dumps(records)
        assert records[0]["attributes"] == dict(
            request_id=request, run_id=run, model="mistral-small-2603", code="UNEXPECTED_ERROR"
        )
        assert telemetry.provider.resource.attributes == {"service.name": "cultural-travel"}
    finally:
        telemetry.close()


def test_nested_context_propagation_to_worker_and_isolation():
    records = []
    telemetry = Telemetry(sink=records.append, batch=False)
    request = str(uuid.uuid4())
    try:
        with telemetry.bind(request_id=request), telemetry.span("http.request"):
            with ThreadPoolExecutor(max_workers=1) as executor:

                def worker():
                    with telemetry.span("agent.run"):
                        pass

                executor.submit(copy_context().run, worker).result()
        with telemetry.span("http.request"):
            pass
        worker, parent, unrelated = records
        assert worker["trace_id"] == parent["trace_id"]
        assert worker["parent_span_id"] == parent["span_id"]
        assert worker["attributes"]["request_id"] == request
        assert unrelated["trace_id"] != parent["trace_id"]
        assert "request_id" not in unrelated["attributes"]
    finally:
        telemetry.close()


def test_export_failure_isolated_and_disabled_telemetry_is_silent():
    def broken(_):
        raise OSError("Private sink detail must not escape")

    telemetry = Telemetry(sink=broken, batch=False)
    with telemetry.span("planning.save"):
        pass
    assert telemetry.exporter.failures == 1
    telemetry.close()
    with DISABLED.span("planning.save"):
        pass


def test_attribute_shapes_cannot_smuggle_data():
    values = safe_attributes(
        dict(
            tool={"secret": "not valid"},
            request_id="private",
            route="/private/person@example.invalid",
            code="SECRET_VALUE",
            result_ids=["Q1", "secret"],
            input_upper_bound=True,
            reported_input_tokens=-1,
            query="private",
        )
    )
    assert values == {"route": "unmatched", "code": "UNEXPECTED_ERROR", "result_ids": ["Q1"]}


def test_batched_export_flushes_real_spans():
    records = []
    telemetry = Telemetry(sink=records.append)
    with telemetry.span("retrieval.search", result_count=2):
        pass
    assert telemetry.flush()
    assert records[0]["name"] == "retrieval.search"
    assert records[0]["duration_ms"] >= 0
    telemetry.close()
