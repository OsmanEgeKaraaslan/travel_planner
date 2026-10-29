"""Synthetic gate checks; these do not establish real model relevance."""

import hashlib
import json
import subprocess
import sys
from copy import deepcopy

import pytest

from app.retrieval_quality import (
    METRIC_VERSION,
    MODEL_IDENTITY,
    RETRIEVAL_VERSION,
    STRATEGIES,
    load_dataset,
    metrics,
    quality_gates,
    summarize,
)


@pytest.fixture
def benchmark(tmp_path):
    cases = []
    for index in range(48):
        positive = index < 40
        cases.append(
            dict(
                id=f"q{index}",
                split="tuning" if index % 2 else "held_out",
                kind="place",
                request={"query": "synthetic"},
                relevance={"Q1": 3} if positive else {},
                rationale="Synthetic test only",
                judged_sources={"Q1": [{"revision": "synthetic"}]} if positive else {},
                slices=["positive", "original"] if positive else ["negative"],
            )
        )
    dataset = tmp_path / "dataset.json"
    dataset.write_text(
        json.dumps(
            dict(
                version="synthetic-v2",
                label_origin="synthetic",
                human_review_status="pending",
                frozen_before_retrieval_measurement=True,
                queries=cases,
            )
        )
    )
    rows = []
    for case in cases:
        for strategy in STRATEGIES:
            ranking = list(case["relevance"]) if strategy != "lexical_only" else []
            rows.append(
                dict(
                    query_id=case["id"],
                    strategy=strategy,
                    ranking=ranking,
                    split=case["split"],
                    slices=case["slices"],
                    latency_ms=10.0,
                    filter_violations=0,
                    evidence_violations=0,
                    mode_fallback=0,
                    **metrics(ranking, case["relevance"]),
                )
            )
    report = dict(
        metric_version=METRIC_VERSION,
        dataset_sha256=hashlib.sha256(dataset.read_bytes()).hexdigest(),
        split="all",
        corpus_hash="a" * 64,
        retrieval_version=RETRIEVAL_VERSION,
        model=deepcopy(MODEL_IDENTITY),
        results=rows,
        summaries=summarize(rows),
    )
    return dataset, report


def test_positive_metrics_are_not_inflated_by_correct_negative_abstention(benchmark):
    dataset, report = benchmark
    assert quality_gates(report, dataset)["passed"]
    summary = summarize(report["results"])["held_out:hybrid"]
    assert summary["positive_queries"] == 20 and summary["negative_queries"] == 4
    assert summary["recall_at_10"] == summary["abstention_accuracy"] == 1


@pytest.mark.parametrize(
    "failure",
    [
        "recall",
        "abstention",
        "latency",
        "nan",
        "filter",
        "evidence",
        "fallback",
        "missing",
        "duplicate",
        "hash",
        "partial",
        "forged_summary",
        "model",
        "version",
        "fingerprint",
    ],
)
def test_gates_fail_closed(benchmark, failure):
    dataset, report = benchmark
    row = next(r for r in report["results"] if r["strategy"] == "hybrid")
    if failure in {"recall", "forged_summary"}:
        for r in report["results"]:
            if r["strategy"] == "hybrid":
                r["ranking"] = []
    elif failure == "abstention":
        next(r for r in report["results"] if r["strategy"] == "hybrid" and r["query_id"] == "q40")[
            "ranking"
        ] = ["Q9"]
    elif failure == "latency":
        for r in report["results"]:
            r["latency_ms"] = 1000.0
    elif failure == "nan":
        row["latency_ms"] = float("nan")
    elif failure in {"filter", "evidence", "fallback"}:
        row[
            {
                "filter": "filter_violations",
                "evidence": "evidence_violations",
                "fallback": "mode_fallback",
            }[failure]
        ] = 1
    elif failure == "missing":
        report["results"].pop()
    elif failure == "duplicate":
        report["results"].append(deepcopy(row))
    elif failure == "hash":
        report["dataset_sha256"] = "wrong"
    elif failure == "partial":
        report["split"] = "held_out"
    elif failure == "model":
        report["model"] = None
    elif failure == "version":
        report["retrieval_version"] = "other"
    elif failure == "fingerprint":
        report["corpus_hash"] = None
    assert not quality_gates(report, dataset)["passed"]


def test_baseline_compatibility_and_regression(benchmark):
    dataset, report = benchmark
    baseline = deepcopy(report)
    assert quality_gates(report, dataset, baseline)["passed"]
    baseline["model"] = {"revision": "other"}
    assert not quality_gates(report, dataset, baseline)["passed"]
    baseline = deepcopy(report)
    # Keep recall/nDCG over absolute floors, but lower reciprocal rank enough.
    for row in report["results"]:
        if row["strategy"] == "hybrid" and row["recall_at_10"] is not None:
            row["ranking"] = ["Q9", "Q1"]
    assert any("Regression" in f for f in quality_gates(report, dataset, baseline)["failures"])


def test_cli_nonzero_exit_and_report_written_without_database(benchmark, tmp_path):
    dataset, report = benchmark
    source, target = tmp_path / "source.json", tmp_path / "result.json"
    source.write_text(json.dumps(report))
    args = [
        sys.executable,
        "-m",
        "app.search_evaluation",
        "--dataset",
        str(dataset),
        "--check-report",
        str(source),
        "--report",
        str(target),
    ]
    assert subprocess.run(args, capture_output=True).returncode == 0
    report["results"].pop()
    source.write_text(json.dumps(report))
    assert subprocess.run(args, capture_output=True).returncode == 2
    assert json.loads(target.read_text())["gates"]["passed"] is False


def test_dataset_rejects_duplicate_and_coerced_labels(benchmark):
    path, _ = benchmark
    data = json.loads(path.read_text())
    data["queries"][0]["relevance"]["Q1"] = True
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="strict grades"):
        load_dataset(path)


def test_original_slice_regression_fails_even_when_absolute_targets_pass(benchmark):
    dataset, report = benchmark
    for row in report["results"]:
        if row["strategy"] == "hybrid" and row["query_id"] in {"q0", "q1", "q2"}:
            row["ranking"] = []
    failures = quality_gates(report, dataset)["failures"]
    assert any("original slice" in f for f in failures)
    assert not any("below 0.85" in f or "below 0.75" in f for f in failures)
