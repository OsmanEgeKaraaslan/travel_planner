"""Offline retrieval metrics and deterministic release gates; no generation/judge API."""

import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any, Literal

from app.ingestion.contracts import MODEL_REVISION, QID
from app.search_contracts import DestinationSearch, PlaceSearch

METRIC_VERSION = "retrieval-v2"
GATE_VERSION = "retrieval-gates-v1"
RETRIEVAL_VERSION = "rrf60-dense036-context160-v3"
MODEL_IDENTITY = {"profile": "bge-small-en-v1.5-cls-v1", "revision": MODEL_REVISION}
STRATEGIES: tuple[Literal["lexical_only", "vector_only", "hybrid"], ...] = (
    "lexical_only",
    "vector_only",
    "hybrid",
)


def load_dataset(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("version") or not data.get("label_origin"):
        raise ValueError("Version and label provenance required")
    if data.get("frozen_before_retrieval_measurement") is not True:
        raise ValueError("Freeze labels before measuring retrieval")
    cases = data["queries"]
    if len(cases) < 40 or len({q["id"] for q in cases}) != len(cases):
        raise ValueError("At least 40 uniquely identified evaluation queries required")
    for case in cases:
        if case["split"] not in {"tuning", "held_out"} or case["kind"] not in {
            "place",
            "destination",
        }:
            raise ValueError("Invalid evaluation split or kind")
        request = (PlaceSearch if case["kind"] == "place" else DestinationSearch)(**case["request"])
        if request.limit != 10:
            raise ValueError("Top-ten metrics require limit=10")
        for qid, grade in case["relevance"].items():
            if not QID.fullmatch(qid) or type(grade) is not int or not 1 <= grade <= 3:
                raise ValueError("Relevance must use QIDs and strict grades 1..3")
            if not case.get("judged_sources", {}).get(qid):
                raise ValueError("Positive labels require saved revision evidence")
        if not case.get("rationale") or not case.get("slices"):
            raise ValueError("Rationale and evaluation slices required")
    return data  # type: ignore[no-any-return]


def metrics(ranking: list[str], relevance: dict[str, int]) -> dict[str, float | None]:
    if len(ranking) != len(set(ranking)):
        raise ValueError("Duplicate entities invalidate retrieval metrics")
    top = ranking[:10]
    relevant = {qid for qid, grade in relevance.items() if grade > 0}
    keys = (
        "recall_at_10",
        "ndcg_at_10",
        "mrr_at_10",
        "hit_rate_at_10",
        "precision_at_10",
        "returned_precision",
    )
    if not relevant:
        return dict.fromkeys(keys) | {"abstention_accuracy": float(not ranking)}
    hits = [index for index, qid in enumerate(top, 1) if qid in relevant]
    dcg = sum((2 ** relevance.get(qid, 0) - 1) / math.log2(i + 2) for i, qid in enumerate(top))
    ideal = sum(
        (2**grade - 1) / math.log2(i + 2)
        for i, grade in enumerate(sorted(relevance.values(), reverse=True)[:10])
    )
    return {
        "recall_at_10": len(hits) / len(relevant),
        "ndcg_at_10": dcg / ideal,
        "mrr_at_10": 1 / hits[0] if hits else 0,
        "hit_rate_at_10": float(bool(hits)),
        "precision_at_10": len(hits) / 10,
        "returned_precision": len(hits) / len(top) if top else 0,
        "abstention_accuracy": None,
    }


def percentile95(values: list[float]) -> float:
    if not values:
        raise ValueError("Cannot calculate a percentile on empty measurements")
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    summaries = {}
    slices = sorted({s for row in rows for s in row["slices"]})
    for scope in ("all", "tuning", "held_out", *("slice/" + s for s in slices)):
        for strategy in STRATEGIES:
            chosen = [
                r
                for r in rows
                if r["strategy"] == strategy
                and (
                    scope == "all"
                    or r["split"] == scope
                    or (scope.startswith("slice/") and scope[6:] in r["slices"])
                )
            ]
            if not chosen:
                continue
            summary: dict[str, Any] = {
                "queries": len(chosen),
                "positive_queries": sum(r["recall_at_10"] is not None for r in chosen),
                "negative_queries": sum(r["abstention_accuracy"] is not None for r in chosen),
                "p95_ms": percentile95([r["latency_ms"] for r in chosen]),
                "median_ms": statistics.median(r["latency_ms"] for r in chosen),
                "filter_violations": sum(r["filter_violations"] for r in chosen),
                "evidence_violations": sum(r["evidence_violations"] for r in chosen),
                "mode_fallbacks": sum(r["mode_fallback"] for r in chosen),
            }
            for key in metrics([], {"Q1": 3}):
                values = [r[key] for r in chosen if r[key] is not None]
                summary[key] = statistics.mean(values) if values else None
            summaries[scope + ":" + strategy] = summary
    return summaries


def quality_gates(
    report: dict[str, Any], dataset: Path, baseline: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Fail closed on incomplete, degraded or incompatible evaluations."""
    failures: list[str] = []
    data = load_dataset(dataset)
    if report.get("metric_version") != METRIC_VERSION:
        failures.append("Incompatible metric version")
    if (
        report.get("retrieval_version") != RETRIEVAL_VERSION
        or report.get("model") != MODEL_IDENTITY
    ):
        failures.append("Incompatible or missing retrieval/model identity")
    corpus_hash = report.get("corpus_hash")
    if not isinstance(corpus_hash, str) or len(corpus_hash) != 64:
        failures.append("Missing corpus fingerprint")
    if report.get("dataset_sha256") != hashlib.sha256(dataset.read_bytes()).hexdigest():
        failures.append("Dataset hash mismatch")
    if report.get("split") != "all":
        failures.append("Release gates require the complete tuning and held-out matrix")
    expected = {(q["id"], s) for q in data["queries"] for s in STRATEGIES}
    rows = report.get("results", [])
    actual = [(r["query_id"], r["strategy"]) for r in rows]
    if set(actual) != expected or len(actual) != len(expected):
        failures.append("Missing or duplicate benchmark rows")
    canonical_rows = []
    cases = {q["id"]: q for q in data["queries"]}
    for row in rows:
        case = cases.get(row["query_id"])
        if case is None or row["strategy"] not in STRATEGIES:
            continue
        ranking = row.get("ranking", [])
        if len(ranking) > 10 or len(ranking) != len(set(ranking)):
            failures.append("Invalid or duplicate ranking")
            continue
        if any(not isinstance(qid, str) or not QID.fullmatch(qid) for qid in ranking):
            failures.append("Invalid ranked entity identity")
            continue
        counts = [row.get(k) for k in ("filter_violations", "evidence_violations", "mode_fallback")]
        latency = row.get("latency_ms")
        if any(type(v) is not int or v < 0 for v in counts) or (
            type(latency) not in {int, float} or not math.isfinite(latency) or latency <= 0
        ):
            failures.append("Invalid counters or latency")
            continue
        canonical_rows.append(
            row
            | {"split": case["split"], "slices": case["slices"]}
            | metrics(ranking, case["relevance"])
        )
    summaries = summarize(canonical_rows) if canonical_rows else {}
    for scope in ("all", "held_out"):
        hybrid = summaries.get(scope + ":hybrid", {})
        lexical = summaries.get(scope + ":lexical_only", {})
        minimum = 20 if scope == "held_out" else 40
        if hybrid.get("positive_queries", 0) < minimum:
            failures.append(f"{scope}: insufficient positive queries")
        if hybrid.get("negative_queries", 0) < (3 if scope == "held_out" else 6):
            failures.append(f"{scope}: insufficient negative queries")
        for key, floor in (
            ("recall_at_10", 0.85),
            ("ndcg_at_10", 0.75),
            ("abstention_accuracy", 1.0),
        ):
            value = hybrid.get(key)
            if value is None or not math.isfinite(value) or value < floor:
                failures.append(f"{scope}: {key} below {floor}")
        delta = (hybrid.get("ndcg_at_10") or 0) - (lexical.get("ndcg_at_10") or 0)
        if delta < 0.05:
            failures.append(f"{scope}: hybrid nDCG improvement below 0.05")
        if not 0 < hybrid.get("p95_ms", float("inf")) < 1000:
            failures.append(f"{scope}: p95 latency must be below 1000ms")
    for strategy in STRATEGIES:
        for key in ("filter_violations", "evidence_violations", "mode_fallbacks"):
            if summaries.get("all:" + strategy, {}).get(key, 1) != 0:
                failures.append(f"{strategy}: {key}")
    # Added easy cases must not hide regressions on the original frozen 40.
    original = summaries.get("slice/original:hybrid")
    if original is None or original.get("positive_queries") != 40:
        failures.append("The original 40-query positive slice is required")
    else:
        for key, floor in (("recall_at_10", 0.93), ("ndcg_at_10", 0.948)):
            if original.get(key) is None or original[key] < floor:
                failures.append(f"original slice: {key} regressed beyond historical 0.02 allowance")
        if original["p95_ms"] >= 1000:
            failures.append("original slice: p95 latency must be below 1000ms")
    if baseline is not None:
        compatible = all(
            report.get(k) == baseline.get(k) and report.get(k) is not None
            for k in (
                "metric_version",
                "dataset_sha256",
                "corpus_hash",
                "retrieval_version",
                "model",
            )
        )
        baseline_gates = quality_gates(baseline, dataset)
        if not compatible or not baseline_gates["passed"]:
            failures.append("Baseline corpus/model/dataset/retrieval versions are incompatible")
        else:
            previous_rows = [
                r | metrics(r["ranking"], cases[r["query_id"]]["relevance"])
                for r in baseline["results"]
            ]
            previous = summarize(previous_rows).get("held_out:hybrid", {})
            current = summaries.get("held_out:hybrid", {})
            for key in ("recall_at_10", "ndcg_at_10", "mrr_at_10"):
                if current.get(key, 0) < previous.get(key, 0) - 0.02:
                    failures.append(f"Regression: held_out {key} fell more than 0.02")
    return {
        "version": GATE_VERSION,
        "passed": not failures,
        "failures": failures,
        "human_review_status": data["human_review_status"],
        "independent_human_validation": data["human_review_status"] == "complete",
    }
