import argparse
import json
import os
import sys
import uuid
from pathlib import Path

from app.db import create_database
from app.ingestion.contracts import IngestionConfig, SourceFailure
from app.ingestion.embeddings import LocalBGE, download_model
from app.ingestion.pipeline import Pipeline, rebuild_publications, revalidate_publications
from app.ingestion.sources import Wikimedia


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Phase 2 automated Wikimedia ingestion; no search API"
    )
    parser.add_argument(
        "command",
        choices=[
            "download-model",
            "run",
            "revalidate",
            "rebuild",
            "hours",
            "wikivoyage",
            "gaps",
            "areas",
        ],
    )
    parser.add_argument("--model-dir", type=Path, default=Path(".models/bge-small-en-v1.5"))
    parser.add_argument(
        "--user-agent",
        default=os.environ.get(
            "WIKIMEDIA_USER_AGENT", "AICulturalTravelPlanner/0.2 (local development ingestion)"
        ),
    )
    parser.add_argument("--resume", type=uuid.UUID)
    parser.add_argument("--force-refresh", action="store_true")
    parser.add_argument(
        "--per-category",
        type=int,
        default=60,
        help="Bounded discovery selection per category, 1..250",
    )
    parser.add_argument(
        "--maxlag", type=int, default=5, help="Read-only lag tolerance, 1..10; default 5"
    )
    parser.add_argument("--wikidata-only", action="store_true")
    parser.add_argument("--report", type=Path, default=Path("ingestion-report.json"))
    parser.add_argument(
        "--extra",
        type=Path,
        help="run: also ingest the places listed by `gaps` (its report file)",
    )
    args = parser.parse_args()
    if args.command != "run" and (args.resume or args.force_refresh):
        parser.error("--resume and --force-refresh apply only to run")
    if args.command == "revalidate":
        engine, sessions = create_database(os.environ["DATABASE_URL"])
        try:
            print(json.dumps(revalidate_publications(sessions)))
            return 0
        finally:
            engine.dispose()
    if args.command == "hours":
        # OpenStreetMap opening hours for catalogue places; no embeddings or model.
        import httpx

        from app.ingestion import hours

        engine, sessions = create_database(os.environ["DATABASE_URL"])
        client = httpx.Client(
            headers={"User-Agent": args.user_agent, "Accept": "application/json"},
            timeout=httpx.Timeout(200, connect=10),
            follow_redirects=False,
            trust_env=False,
        )
        try:
            print(json.dumps(hours.apply(sessions, hours.fetch(client))))
            return 0
        except SourceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            client.close()
            engine.dispose()
    if args.command == "gaps":
        # Places plans asked for that the catalogue lacks, resolved to Wikidata IDs;
        # nothing is published until `run --extra <report>` checks them.
        from app.ingestion import gaps

        config = IngestionConfig(user_agent=args.user_agent, maxlag=args.maxlag)
        try:
            source = Wikimedia(config)
        except ValueError as exc:
            parser.error(str(exc))
        engine, sessions = create_database(os.environ["DATABASE_URL"])
        try:
            found = gaps.find(sessions, source)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(found, indent=2, ensure_ascii=False), "utf-8")
            print(json.dumps({k: len(v) for k, v in found.items()}))
            return 0
        except SourceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            source.close()
            engine.dispose()
    if args.command == "areas":
        # London districts and boroughs (Wikidata, CC0) for reading where travellers
        # stay and which parts of London to keep to or avoid; never places to visit.
        from app.ingestion import areas

        config = IngestionConfig(user_agent=args.user_agent, maxlag=args.maxlag)
        try:
            source = Wikimedia(config)
        except ValueError as exc:
            parser.error(str(exc))
        engine, sessions = create_database(os.environ["DATABASE_URL"])
        try:
            print(json.dumps(areas.store(sessions, areas.fetch(source))))
            return 0
        except SourceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            source.close()
            engine.dispose()
    if args.command == "wikivoyage":
        # Wikivoyage London guide listings; no embeddings. Listed Wikidata IDs that are
        # not catalogued yet join the next `run`.
        from app.ingestion import wikivoyage

        config = IngestionConfig(user_agent=args.user_agent, maxlag=args.maxlag)
        try:
            source = Wikimedia(config)
        except ValueError as exc:
            parser.error(str(exc))
        engine, sessions = create_database(os.environ["DATABASE_URL"])
        try:
            print(json.dumps(wikivoyage.store(sessions, wikivoyage.fetch(source))))
            return 0
        except SourceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            source.close()
            engine.dispose()
    if args.command == "download-model":
        download_model(args.model_dir, "AICulturalTravelPlanner/0.2 local-model-download")
        print("Pinned model downloaded and checksummed; no API billing")
        return 0
    config = IngestionConfig(
        user_agent=args.user_agent,
        wikipedia=not args.wikidata_only,
        maxlag=args.maxlag,
        per_category=args.per_category,
    )
    try:
        source = Wikimedia(config)
    except ValueError as exc:
        parser.error(str(exc))
    encoder = LocalBGE(args.model_dir)
    engine, sessions = create_database(os.environ["DATABASE_URL"])
    try:
        extra = (
            json.loads(args.extra.read_text(encoding="utf-8")).get("extra", [])
            if args.extra
            else []
        )
        pipeline = Pipeline(sessions, config, source, encoder, extra)
        report = (
            rebuild_publications(pipeline)
            if args.command == "rebuild"
            else pipeline.execute(args.resume, force_refresh=args.force_refresh)
        )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k: v for k, v in report.items() if k != "quality_sample"}, indent=2))
        # Count gate failure is never reported as complete Phase 2 acceptance.
        return 0 if report["minimum_count_gate"] else 2
    except SourceFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        source.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
