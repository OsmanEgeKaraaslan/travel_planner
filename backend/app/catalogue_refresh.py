"""Operator-only monthly catalogue refresh: ingestion, then the frozen retrieval gates.

Ingestion publishes record by record into the live catalogue (each record is still
licence-, depth- and evidence-gated), so the gates run afterwards and an encrypted
backup taken just before (deploy/refresh.sh) is the restore point. The result goes to
a small status file the host monitor reads. Never a model tool or HTTP endpoint.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.release_ops import connection_url

# A gate run that fails only on latency is retried once: the refresh shares a small
# host with live traffic, and a single slow sample should not page the operator.
LATENCY_ONLY = "p95 latency"
Runner = Callable[[list[str], dict[str, str], float], int]


def run_process(args: list[str], env: dict[str, str], timeout: float) -> int:
    # Child output stays out of the journal: it can contain page titles and URLs.
    done = subprocess.run(
        args,
        env=env,
        timeout=timeout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return done.returncode


def evaluate(
    runner: Runner, env: dict[str, str], model_dir: Path, dataset: Path, report: Path
) -> dict[str, Any]:
    code = runner(
        [
            sys.executable,
            "-m",
            "app.search_evaluation",
            "--dataset",
            str(dataset),
            "--model-dir",
            str(model_dir),
            "--report",
            str(report),
        ],
        env,
        1800,
    )
    try:
        gates = json.loads(report.read_text(encoding="utf-8"))["gates"]
    except (OSError, ValueError, KeyError):
        return {"passed": False, "failures": [f"evaluation exited {code} without a report"]}
    return {"passed": bool(gates["passed"]) and code == 0, "failures": list(gates["failures"])}


def refresh(
    mode: str,
    model_dir: Path,
    dataset: Path,
    reports: Path,
    database_url: str,
    runner: Runner | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    runner = runner or run_process  # looked up at call time
    agent = os.environ.get("WIKIMEDIA_USER_AGENT", "")
    contact = ("@" in agent or "http" in agent) and "replace-with" not in agent
    if not contact:
        # Wikimedia's policy requires a contactable User-Agent; the CLI checks it in
        # both modes, even though rebuild reads only stored revisions.
        raise ValueError("WIKIMEDIA_USER_AGENT needs a contact URL or email")
    env = dict(os.environ) | {
        "DATABASE_URL": database_url.replace("postgresql:", "postgresql+psycopg:", 1)
    }
    started = now()
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    ingest_report = reports / f"ingest-{stamp}.json"
    command = [sys.executable, "-m", "app.ingestion.cli", mode, "--model-dir", str(model_dir)]
    command += ["--report", str(ingest_report)]
    begin = time.monotonic()
    ingest_exit = runner(command, env, 2 * 3600)
    ingest_seconds = round(time.monotonic() - begin)
    counts: dict[str, Any] = {}
    try:
        report = json.loads(ingest_report.read_text(encoding="utf-8"))
        counts = {
            k: report[k]
            for k in ("published_entities_this_run", "minimum_count_gate")
            if k in report
        }
    except (OSError, ValueError):
        pass
    gates: dict[str, Any] = {"passed": False, "failures": ["not run: ingestion failed"]}
    attempts = 0
    # The CLI exits 2 both for usage errors and for a failed count gate after records
    # were published; only the latter writes a report, and only then is it measured.
    if ingest_exit == 0 or (ingest_exit == 2 and counts):
        for attempts in (1, 2):
            gates = evaluate(
                runner, env, model_dir, dataset, reports / f"retrieval-{stamp}-{attempts}.json"
            )
            latency_only = gates["failures"] and all(
                LATENCY_ONLY in failure for failure in gates["failures"]
            )
            if gates["passed"] or not latency_only:
                break
    return {
        "finished_at": now().isoformat(),
        "mode": mode,
        "ingest_exit": ingest_exit,
        "ingest_seconds": ingest_seconds,
        **counts,
        "gates_passed": gates["passed"],
        "gate_failures": gates["failures"][:10],
        "evaluation_attempts": attempts,
        "passed": ingest_exit == 0 and bool(gates["passed"]),
    }


def write_status(path: Path, status: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, delete=False, encoding="utf-8", suffix=".tmp"
    ) as file:
        json.dump(status, file, sort_keys=True)
    os.replace(file.name, path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["run", "rebuild"], default="run")
    parser.add_argument("--model-dir", type=Path, default=Path("/models/bge-small"))
    parser.add_argument(
        "--dataset", type=Path, default=Path("/app/data/evaluation/batch3-queries-v2.json")
    )
    parser.add_argument("--reports", type=Path, default=Path("/reports"))
    args = parser.parse_args()
    try:
        # Migration role: catalogue tables are read-only for the runtime role.
        status = refresh(
            args.mode, args.model_dir, args.dataset, args.reports, connection_url("MIGRATION")
        )
    except Exception as exc:  # noqa: BLE001 - never print URLs, SQL or raw errors
        status = {
            "finished_at": datetime.now(UTC).isoformat(),
            "mode": args.mode,
            "passed": False,
            "error_type": type(exc).__name__,
        }
    write_status(args.reports / "catalogue-status.json", status)
    print(json.dumps(status))
    raise SystemExit(0 if status["passed"] else 1)


if __name__ == "__main__":
    main()
