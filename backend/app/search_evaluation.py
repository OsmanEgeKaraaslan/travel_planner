"""Operator-only reproducible benchmark; never invoked by a public API request."""

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import text

from app.db import create_database
from app.search import QueryEncoder, SearchService
from app.search_contracts import DestinationSearch, PlaceSearch


def metrics(ranking: list[str], relevance: dict[str, int]) -> dict[str, float]:
    relevant = {qid for qid, grade in relevance.items() if grade > 0}
    if not relevant:
        correct = float(not ranking)
        return {"recall_at_10": correct, "ndcg_at_10": correct}
    dcg = sum(
        (2 ** relevance.get(qid, 0) - 1) / math.log2(i + 2) for i, qid in enumerate(ranking[:10])
    )
    ideal = sum(
        (2**grade - 1) / math.log2(i + 2)
        for i, grade in enumerate(sorted(relevance.values(), reverse=True)[:10])
    )
    return {
        "recall_at_10": len(set(ranking[:10]) & relevant) / len(relevant),
        "ndcg_at_10": dcg / ideal if ideal else 0,
    }


def percentile95(values: list[float]) -> float:
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)]


def evaluate(dataset: Path, model_dir: Path, split: str) -> dict[str, Any]:
    data = json.loads(dataset.read_text(encoding="utf-8"))
    if len(data["queries"]) != 40 or len({q["id"] for q in data["queries"]}) != 40:
        raise ValueError("A versioned 40-query dataset with unique identifiers is required")
    queries = [q for q in data["queries"] if split == "all" or q["split"] == split]
    if not queries:
        raise ValueError("Empty evaluation split")
    started = time.perf_counter()
    encoder = QueryEncoder(model_dir)
    load_seconds = time.perf_counter() - started
    engine, sessions = create_database(os.environ["DATABASE_URL"])
    service = SearchService(sessions, encoder)
    rows = []
    try:
        with engine.connect() as db:
            corpus = {
                key: db.scalar(text(sql))
                for key, sql in {
                    "places": "SELECT count(*) FROM places WHERE status='active'",
                    "destinations": "SELECT count(*) FROM destinations WHERE status='active'",
                    "published_documents": (
                        "SELECT count(*) FROM semantic_documents WHERE published"
                    ),
                    "embeddings": "SELECT count(*) FROM document_embeddings",
                }.items()
            }
            corpus_hash = db.scalar(
                text("""SELECT md5(string_agg(id::text||content_hash,'' ORDER BY id))
                                        FROM semantic_documents WHERE published""")
            )
        strategies: tuple[Literal["hybrid", "lexical_only", "vector_only"], ...] = (
            "lexical_only",
            "vector_only",
            "hybrid",
        )
        # Warm each branch before measuring; queries themselves are not cached.
        service.search(PlaceSearch(query="cultural history"))
        for case in queries:
            request = (PlaceSearch if case["kind"] == "place" else DestinationSearch)(
                **case["request"]
            )
            for strategy in strategies:
                started = time.perf_counter()
                result = service.search(request, strategy)
                elapsed = (time.perf_counter() - started) * 1000
                ranking = [hit.wikidata_id for hit in result.results]
                if result.mode != strategy:
                    raise RuntimeError(
                        "Benchmark requires working local model and profile; no fallback"
                    )
                assert len(ranking) == len(set(ranking))
                assert result.evidence_tokens <= 6000
                assert all(e.citations for h in result.results for e in h.evidence)
                rows.append(
                    dict(
                        query_id=case["id"],
                        split=case["split"],
                        kind=case["kind"],
                        strategy=strategy,
                        mode=result.mode,
                        ranking=ranking,
                        latency_ms=elapsed,
                        evidence_tokens=result.evidence_tokens,
                        **metrics(ranking, case["relevance"]),
                    )
                )
        summaries = {}
        for scope in ("all", "tuning", "held_out"):
            for strategy in strategies:
                selected = [
                    row
                    for row in rows
                    if row["strategy"] == strategy and (scope == "all" or row["split"] == scope)
                ]
                if not selected:
                    continue
                summaries[scope + ":" + strategy] = dict(
                    queries=len(selected),
                    recall_at_10=statistics.mean(row["recall_at_10"] for row in selected),
                    ndcg_at_10=statistics.mean(row["ndcg_at_10"] for row in selected),
                    p95_ms=percentile95([row["latency_ms"] for row in selected]),
                    median_ms=statistics.median(row["latency_ms"] for row in selected),
                )
        return dict(
            dataset_version=data["version"],
            dataset_sha256=hashlib.sha256(dataset.read_bytes()).hexdigest(),
            label_origin=data["label_origin"],
            human_review_status=data["human_review_status"],
            split=split,
            corpus=corpus,
            corpus_hash=corpus_hash,
            environment=dict(
                platform=platform.platform(),
                python=platform.python_version(),
                model_threads=2,
                model_load_and_warmup_seconds=load_seconds,
                cpu_limit=read_limit("/sys/fs/cgroup/cpu.max"),
                memory_limit=read_limit("/sys/fs/cgroup/memory.max"),
                memory_peak_bytes=read_limit("/sys/fs/cgroup/memory.peak"),
            ),
            paid_api_calls=0,
            summaries=summaries,
            results=rows,
        )
    finally:
        engine.dispose()


def read_limit(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--split", choices=["all", "tuning", "held_out"], default="all")
    args = parser.parse_args()
    report = evaluate(args.dataset, args.model_dir, args.split)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summaries"], indent=2))


if __name__ == "__main__":
    main()
