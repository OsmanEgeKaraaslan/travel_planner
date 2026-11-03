"""Operator-only reproducible benchmark; never invoked by a public API request."""

import argparse
import hashlib
import json
import os
import platform
import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Engine, text

from app.db import create_database
from app.retrieval_audit import audit_results
from app.retrieval_quality import (
    METRIC_VERSION,
    RETRIEVAL_VERSION,
    STRATEGIES,
    load_dataset,
    metrics,
    quality_gates,
    summarize,
)
from app.search import QueryEncoder, SearchService
from app.search_contracts import DestinationSearch, PlaceSearch


def corpus_fingerprint(engine: Engine) -> str:
    """Include permissions, filters, evidence and profile data, not only text hashes."""
    tables = {
        "semantic_documents": (
            "id,place_id,destination_id,language,content_hash,template_version,manifest,published"
        ),
        "source_records": "id,place_id,destination_id,revision,status,licence,permissions",
        "source_assertions": "id,source_id,revision,key,value,pointer",
        "document_evidence": "document_id,assertion_id",
        "document_embeddings": "document_id,profile_id,content_hash,vector",
        "embedding_profiles": "id,name,revision,model,dimension,configuration",
        "places": "id,name,status,merged_into_id,primary_category,latitude,longitude",
        "destinations": "id,name,status,country_code,coverage,latitude,longitude",
        "entity_tags": "place_id,destination_id,external_id,assertion_id",
        "destination_places": "place_id,destination_id,relationship,is_primary",
    }
    digests = {}
    with engine.connect() as db:
        db = db.execution_options(isolation_level="REPEATABLE READ")
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        for table, columns in tables.items():
            # Identifiers are fixed developer constants, never user input.
            digests[table] = db.scalar(
                text(
                    "SELECT md5(string_agg(value,',' ORDER BY value)) FROM "
                    "(SELECT row_to_json(r)::text AS value FROM "
                    f"(SELECT {columns} FROM {table}) r) s"
                )
            )
    return hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()


def evaluate(dataset: Path, model_dir: Path, split: str) -> dict[str, Any]:
    data = load_dataset(dataset)
    queries = [q for q in data["queries"] if split == "all" or q["split"] == split]
    if not queries:
        raise ValueError("Empty evaluation split")
    started = time.perf_counter()
    encoder = QueryEncoder(model_dir, cache_capacity=0)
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
        corpus_hash = corpus_fingerprint(engine)
        strategies: tuple[Literal["hybrid", "lexical_only", "vector_only"], ...] = STRATEGIES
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
                # No-positive-term queries intentionally abstain before embedding.
                intentional_abstention = not result.results and any(
                    "positive searchable term" in warning for warning in result.warnings
                )
                filters, evidence = audit_results(request, result, sessions)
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
                        slices=case["slices"],
                        filter_violations=filters,
                        evidence_violations=evidence,
                        mode_fallback=int(result.mode != strategy and not intentional_abstention),
                        **metrics(ranking, case["relevance"]),
                    )
                )
        summaries = summarize(rows)
        if corpus_hash != corpus_fingerprint(engine):
            raise ValueError("Corpus changed during evaluation; rerun against a stable catalogue")
        return dict(
            metric_version=METRIC_VERSION,
            retrieval_version=RETRIEVAL_VERSION,
            model={"profile": encoder.name, "revision": encoder.revision},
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
                embedding_cache_enabled=False,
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
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--check-report", type=Path, help="Recheck a saved report without DB/model")
    parser.add_argument("--baseline", type=Path, help="Optional compatible regression baseline")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--split", choices=["all", "tuning", "held_out"], default="all")
    args = parser.parse_args()
    if args.check_report:
        report = json.loads(args.check_report.read_text(encoding="utf-8"))
        cases = {q["id"]: q for q in load_dataset(args.dataset)["queries"]}
        for row in report["results"]:
            if row["query_id"] in cases:
                case = cases[row["query_id"]]
                row.update(split=case["split"], slices=case["slices"])
                row.update(metrics(row["ranking"], case["relevance"]))
        report["summaries"] = summarize(report["results"])
    else:
        if not args.model_dir:
            parser.error("--model-dir required unless --check-report is supplied")
        report = evaluate(args.dataset, args.model_dir, args.split)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    report["gates"] = quality_gates(report, args.dataset, baseline)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summaries": report["summaries"], "gates": report["gates"]}, indent=2))
    raise SystemExit(0 if report["gates"]["passed"] else 2)


if __name__ == "__main__":
    main()
