import json
import uuid

from app.telemetry_report import report


def span(name, **attrs):
    return dict(
        event="travel.span",
        version=1,
        name=name,
        duration_ms=10.0,
        error=False,
        trace_id="a" * 32,
        attributes=attrs,
    )


def test_operator_report_separates_reported_usage_from_bounds_and_cache():
    rows = [
        span(
            "model.choose",
            input_upper_bound=1000,
            output_upper_bound=1500,
            reported_input_tokens=100,
            reported_output_tokens=10,
            usage_status="reported",
        ),
        span(
            "model.choose", input_upper_bound=1000, output_upper_bound=1500, usage_status="missing"
        ),
        span("retrieval.encode", cache_status="hit"),
        span("retrieval.encode", cache_status="miss"),
    ]
    rows[1]["error"] = True
    rows[1]["attributes"]["code"] = "TIMEOUT"
    result = report(map(json.dumps, rows))
    assert result["model_usage"]["reported_input_tokens"] == 100
    assert result["model_usage"]["input_upper_bound"] == 2000
    assert result["model_usage"]["unknown_calls"] == 1
    assert result["embedding_cache"] == {"hit": 1, "miss": 1}
    assert result["errors"] == {"model.choose:TIMEOUT": 1}
    assert result["operations"]["model.choose"]["p95_ms"] == 10


def test_report_filters_run_and_never_echoes_malformed_lines_or_content():
    target = uuid.uuid4()
    lines = [
        json.dumps(span("agent.run", run_id=str(target), query="PRIVATE")),
        json.dumps(span("agent.run", run_id=str(uuid.uuid4()))),
        "PRIVATE raw error",
        json.dumps({"event": "travel.span", "name": "PRIVATE", "duration_ms": 3}),
    ]
    result = report(lines, target)
    assert result["spans"] == 1 and result["ignored_lines"] == 2
    assert "PRIVATE" not in json.dumps(result)
