"""Allowlisted local OpenTelemetry spans. No remote exporter or raw content capture."""

import json
import logging
import re
import threading
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import Span, Status, StatusCode, get_current_span

from app.retrieval_quality import RETRIEVAL_VERSION

IDENTITY: ContextVar[dict[str, str] | None] = ContextVar("travel_trace_identity", default=None)
SPAN_NAMES = frozenset(
    {
        "http.request",
        "agent.admit",
        "agent.run",
        "agent.tool",
        "agent.persist",
        "retrieval.search",
        "retrieval.encode",
        "retrieval.lexical",
        "retrieval.vector",
        "retrieval.fusion",
        "retrieval.evidence",
        "model.choose",
        "provider.call",
        "budget.settle",
        "budget.finish",
        "planning.propose",
        "planning.save",
        "planning.load",
        "planning.edit",
        "review.prepare",
        "review.get",
        "review.decide",
        "model.load",
    }
)
TOOLS = frozenset(
    {
        "search_places",
        "search_destinations",
        "get_place_details",
        "check_visiting_info",
        "check_ticket_options",
        "web_search",
        "calculate_routes",
        "search_restaurants",
        "generate_or_optimize_itinerary",
        "save_itinerary",
        "load_itinerary",
    }
)
ERRORS = frozenset(
    {
        "CANCELLED",
        "TIMEOUT",
        "LIVE_DISABLED",
        "UNSUPPORTED",
        "BUDGET_DENIED",
        "RATE_LIMITED",
        "CIRCUIT_OPEN",
        "REPLAY_DENIED",
        "REPLAY_CONFLICT",
        "ACCOUNTING_ANOMALY",
        "PROVIDER_DENIED",
        "PROVIDER_UNAVAILABLE",
        "BAD_PROVIDER_RESPONSE",
        "REDIRECT_DENIED",
        "ENCODING_UNSUPPORTED",
        "RESPONSE_TOO_LARGE",
        "EXTERNAL_LIMIT",
        "TOKEN_LIMIT",
        "INVALID_MODEL_ACTION",
        "INVALID_TOOL_RESULT",
        "INVALID_TOOL",
        "INVALID_INPUT",
        "TOOL_LIMIT",
        "EVIDENCE_LIMIT",
        "APPROVAL_REQUIRED",
        "REPEATED_ACTION",
        "STEP_LIMIT",
        "LLM_LIMIT",
        "LIVE_MODEL_REQUIRED",
        "EXECUTION_FAILED",
        "CONCURRENCY_LIMIT",
        "DAILY_RUN_LIMIT",
        "WORKER_UNAVAILABLE",
        "UNAUTHENTICATED",
        "NOT_FOUND",
        "REVISION_CONFLICT",
        "IDEMPOTENCY_CONFLICT",
        "REVIEW_STALE",
        "REVIEW_EXPIRED",
        "REVIEW_CONFLICT",
        "REVIEW_HASH_MISMATCH",
        "PROVISIONAL_ACCEPTANCE_REQUIRED",
        "PLAN_NOT_SAVEABLE",
        "PROPOSAL_EXPIRED",
        "PROPOSAL_ALREADY_SAVED",
        "ITINERARY_LIMIT",
        "REVISION_LIMIT",
        "PROPOSAL_LIMIT",
        "CANDIDATE_LIMIT",
        "CANDIDATE_UNAVAILABLE_OR_OUTSIDE_DESTINATION",
        "FORBIDDEN",
        "INTERNAL_ERROR",
        "DATABASE_UNAVAILABLE",
        "UNEXPECTED_ERROR",
        "SEARCH_LIMIT",
    }
)
ENUMS = {
    "retrieval_version": {RETRIEVAL_VERSION},
    "provider": {"mistral", "gemini", "brave", "tavily", "geoapify", "ors", "tfl"},
    "model": {"mistral-small-2603", "gemini-2.5-flash"},
    "mode": {"local", "live", "hybrid", "lexical_only", "vector_only"},
    "cache_status": {"hit", "miss", "wait_hit", "bypass", "disabled"},
    "status": {
        "ok",
        "error",
        "partial",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
        "pending",
        "applied",
        "rejected",
        "expired",
    },
    "usage_status": {"reported", "missing", "invalid", "unavailable", "not_dispatched"},
    "accounting_status": {"usage_priced", "policy_priced", "maximum_exposure"},
    "method": {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"},
    "profile": {"bge-small-en-v1.5-cls-v1"},
}
NUMBERS = frozenset(
    {
        "status_code",
        "result_count",
        "evidence_tokens",
        "candidate_count",
        "lexical_candidates",
        "vector_candidates",
        "revision",
        "cache_entries",
        "input_upper_bound",
        "output_upper_bound",
        "reported_input_tokens",
        "reported_output_tokens",
        "reserved_cost_micro",
        "settled_cost_micro",
        "model_calls",
        "tool_calls",
        "external_attempts",
        "unknown_usage_calls",
    }
)


def safe_attributes(values: dict[str, Any], routes: frozenset[str] = frozenset()) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in values.items():
        if key in {"request_id", "run_id"}:
            try:
                result[key] = str(uuid.UUID(str(value)))
            except ValueError:
                pass
        elif key == "route":
            result[key] = value if isinstance(value, str) and value in routes else "unmatched"
        elif key == "tool" and isinstance(value, str) and value in TOOLS:
            result[key] = value
        elif key == "code" and isinstance(value, str):
            result[key] = value if value in ERRORS else "UNEXPECTED_ERROR"
        elif key in ENUMS and isinstance(value, str) and value in ENUMS[key]:
            result[key] = value
        elif key in NUMBERS and type(value) is int and 0 <= value <= 1_000_000_000:
            result[key] = value
        elif key in {"dispatch_recorded", "http_attempted", "replayed"} and type(value) is bool:
            result[key] = value
        elif (
            key == "model_revision"
            and isinstance(value, str)
            and re.fullmatch(r"[0-9a-f]{40}", value)
        ):
            result[key] = value
        elif key == "result_ids" and isinstance(value, (list, tuple)):
            result[key] = [
                x
                for x in value[:20]
                if isinstance(x, str) and len(x) <= 32 and re.fullmatch(r"Q[1-9][0-9]*", x)
            ]
    return result


_logger = logging.getLogger("travel.telemetry")
_logger_lock = threading.Lock()


def json_log(record: dict[str, Any]) -> None:
    with _logger_lock:
        if not _logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            _logger.addHandler(handler)
            _logger.setLevel(logging.INFO)
            _logger.propagate = False
    _logger.info(json.dumps(record, separators=(",", ":"), allow_nan=False))


class LocalExporter(SpanExporter):
    def __init__(self, sink: Callable[[dict[str, Any]], None]):
        self.sink, self.failures = sink, 0
        self.routes: frozenset[str] = frozenset()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            context = span.context
            if context is None or span.name not in SPAN_NAMES:
                continue
            record = {
                "event": "travel.span",
                "version": 1,
                "name": span.name,
                "trace_id": format(context.trace_id, "032x"),
                "span_id": format(context.span_id, "016x"),
                "parent_span_id": format(span.parent.span_id, "016x") if span.parent else None,
                "started_unix_ns": span.start_time,
                "duration_ms": max(0, ((span.end_time or 0) - (span.start_time or 0)) / 1e6),
                "error": span.status.status_code == StatusCode.ERROR,
                "attributes": safe_attributes(dict(span.attributes or {}), self.routes),
            }
            try:
                self.sink(record)
            except Exception:
                # A broken log sink must not break a trip write or print its exception.
                self.failures += 1
                return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


class SafeSpan:
    def __init__(self, span: Span | None, routes: frozenset[str]):
        self.span, self.routes = span, routes

    def set(self, **values: Any) -> None:
        if self.span:
            for key, value in safe_attributes(values, self.routes).items():
                self.span.set_attribute(key, value)

    def fail(self, code: str) -> None:
        self.set(code=code)
        if self.span:
            self.span.set_status(Status(StatusCode.ERROR))


class Telemetry:
    def __init__(
        self,
        enabled: bool = True,
        *,
        sink: Callable[[dict[str, Any]], None] = json_log,
        batch: bool = True,
    ):
        self.provider: TracerProvider | None = None
        self.exporter = LocalExporter(sink)
        if enabled:
            # An isolated provider ignores OTEL exporter/resource environment settings.
            self.provider = TracerProvider(
                sampler=ALWAYS_ON,
                resource=Resource({"service.name": "cultural-travel"}),
                span_limits=SpanLimits(max_attributes=32, max_events=0, max_links=0),
                shutdown_on_exit=False,
            )
            processor = (
                BatchSpanProcessor(
                    self.exporter,
                    max_queue_size=256,
                    max_export_batch_size=32,
                    schedule_delay_millis=500,
                )
                if batch
                else SimpleSpanProcessor(self.exporter)
            )
            self.provider.add_span_processor(processor)

    @contextmanager
    def bind(self, **identity: str) -> Iterator[None]:
        token = IDENTITY.set((IDENTITY.get() or {}) | safe_attributes(identity))
        try:
            yield
        finally:
            IDENTITY.reset(token)

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[SafeSpan]:
        if self.provider is None or name not in SPAN_NAMES:
            yield SafeSpan(None, self.exporter.routes)
            return
        tracer = self.provider.get_tracer("travel.manual", "1")
        with tracer.start_as_current_span(
            name, record_exception=False, set_status_on_exception=False
        ) as span:
            safe = SafeSpan(span, self.exporter.routes)
            safe.set(**((IDENTITY.get() or {}) | attributes))
            try:
                yield safe
            except BaseException as exc:
                safe.fail(getattr(exc, "code", "UNEXPECTED_ERROR"))
                raise

    def flush(self) -> bool:
        return self.provider.force_flush(timeout_millis=2000) if self.provider else True

    def current(self) -> SafeSpan:
        return SafeSpan(get_current_span() if self.provider else None, self.exporter.routes)

    def close(self) -> None:
        if self.provider:
            self.provider.shutdown()


DISABLED = Telemetry(False)
P = ParamSpec("P")
R = TypeVar("R")


def observed(name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            telemetry: Telemetry = getattr(args[0], "telemetry", DISABLED) if args else DISABLED
            with telemetry.span(name) as span:
                result = function(*args, **kwargs)
                if name == "agent.admit" and isinstance(result, tuple) and len(result) == 2:
                    span.set(run_id=str(result[0]), replayed=not result[1])
                if name == "retrieval.search":
                    hits = getattr(result, "results", [])
                    span.set(
                        retrieval_version=RETRIEVAL_VERSION,
                        mode=getattr(result, "mode", None),
                        result_count=len(hits),
                        evidence_tokens=getattr(result, "evidence_tokens", None),
                        profile=getattr(result, "profile", None),
                        result_ids=[hit.wikidata_id for hit in hits],
                    )
                elif name == "agent.tool":
                    tool = args[1] if len(args) > 1 else kwargs.get("name")
                    span.set(tool=tool, status=getattr(result, "status", None))
                    code = getattr(result, "code", None)
                    if code:
                        span.set(code=code)
                    if getattr(result, "status", None) in {"error", "unsupported"}:
                        span.fail(code or "UNEXPECTED_ERROR")
                elif name.startswith("planning."):
                    span.set(revision=getattr(result, "revision", None))
                elif name.startswith("review."):
                    span.set(status=getattr(result, "status", None))
                return result

        return wrapped

    return decorate
