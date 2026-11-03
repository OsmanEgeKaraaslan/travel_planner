"""Catalogue refresh orchestration with a fake process runner; no network, model or DB."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app import catalogue_refresh

URL = "postgresql://travel_migrate:synthetic-refresh@db:5432/travel"
NOW = datetime(2027, 1, 1, 4, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def user_agent(monkeypatch):
    monkeypatch.setenv("WIKIMEDIA_USER_AGENT", "TravelPlannerTest/1.0 (ops@example.invalid)")


def test_live_ingestion_requires_a_contactable_user_agent(tmp_path, monkeypatch):
    for agent in ("", "TravelPlanner/1.0", "X/1.0 (replace-with-contact-url-or-email)"):
        monkeypatch.setenv("WIKIMEDIA_USER_AGENT", agent)
        with pytest.raises(ValueError):
            refresh(Fake(), tmp_path)
    with pytest.raises(ValueError):
        refresh(Fake(), tmp_path, mode="rebuild")  # The CLI checks it in both modes.


class Fake:
    """Writes the ingestion/evaluation reports the real CLIs would write."""

    def __init__(self, ingest_exit=0, gates=None):
        self.ingest_exit = ingest_exit
        self.gates = list(gates or [{"passed": True, "failures": []}])
        self.calls = []

    def __call__(self, args, env, timeout):
        self.calls.append((args, env))
        report = Path(args[args.index("--report") + 1])
        if args[2] == "app.ingestion.cli":
            if self.ingest_exit in (0, 2):
                report.write_text(
                    json.dumps(
                        {
                            "published_entities_this_run": 12,
                            "minimum_count_gate": self.ingest_exit == 0,
                            "quality_sample": ["Page title that must not reach status"],
                        }
                    )
                )
            return self.ingest_exit
        gates = self.gates.pop(0)
        report.write_text(json.dumps({"gates": gates, "results": []}))
        return 0 if gates["passed"] else 2


def refresh(fake, tmp_path, mode="run"):
    return catalogue_refresh.refresh(
        mode, Path("/models/bge-small"), Path("/data/q.json"), tmp_path, URL, fake, lambda: NOW
    )


def test_successful_refresh_runs_ingestion_then_gates_with_psycopg_url(tmp_path):
    fake = Fake()
    status = refresh(fake, tmp_path)
    assert status["passed"] and status["gates_passed"] and status["evaluation_attempts"] == 1
    assert status["published_entities_this_run"] == 12
    (ingest, env), (evaluation, _) = fake.calls
    assert ingest[2:4] == ["app.ingestion.cli", "run"]
    assert evaluation[2] == "app.search_evaluation" and "--baseline" not in evaluation
    assert env["DATABASE_URL"].startswith("postgresql+psycopg://")
    assert "quality_sample" not in json.dumps(status)


def test_latency_only_failure_is_retried_once_but_quality_failure_is_not(tmp_path):
    slow = {"passed": False, "failures": ["held_out: p95 latency must be below 1000ms"]}
    fake = Fake(gates=[slow, {"passed": True, "failures": []}])
    status = refresh(fake, tmp_path)
    assert status["passed"] and status["evaluation_attempts"] == 2

    worse = {
        "passed": False,
        "failures": ["held_out: recall_at_10 below 0.85", slow["failures"][0]],
    }
    fake = Fake(gates=[worse])
    status = refresh(fake, tmp_path)
    assert not status["passed"] and status["evaluation_attempts"] == 1
    assert status["gate_failures"][0] == "held_out: recall_at_10 below 0.85"


def test_ingestion_failure_skips_gates_and_count_gate_failure_still_measures(tmp_path):
    fake = Fake(ingest_exit=1)
    status = refresh(fake, tmp_path)
    assert not status["passed"] and len(fake.calls) == 1
    assert status["gate_failures"] == ["not run: ingestion failed"]

    fake = Fake(ingest_exit=2)
    status = refresh(fake, tmp_path)
    assert not status["passed"] and status["gates_passed"] and len(fake.calls) == 2
    assert status["minimum_count_gate"] is False


def test_usage_error_exit_two_without_report_is_not_a_count_gate(tmp_path):
    def runner(args, env, timeout):
        return 2  # argparse usage error: no report written.

    status = refresh(runner, tmp_path)
    assert not status["passed"] and status["evaluation_attempts"] == 0


def test_missing_evaluation_report_fails_closed(tmp_path):
    def runner(args, env, timeout):
        return 0  # Neither CLI writes a report.

    status = refresh(runner, tmp_path, mode="rebuild")
    assert not status["passed"]
    assert status["gate_failures"] == ["evaluation exited 0 without a report"]


def test_main_writes_status_without_credentials(tmp_path, monkeypatch, capsys):
    secret = tmp_path / "migration_url"
    secret.write_text(URL)
    monkeypatch.setenv("MIGRATION_DATABASE_URL_FILE", str(secret))
    monkeypatch.setattr(catalogue_refresh, "run_process", Fake())
    monkeypatch.setattr(
        "sys.argv", ["refresh", "--reports", str(tmp_path), "--dataset", "/data/q.json"]
    )
    with pytest.raises(SystemExit) as exit_info:
        catalogue_refresh.main()
    assert exit_info.value.code == 0
    status = json.loads((tmp_path / "catalogue-status.json").read_text())
    printed = capsys.readouterr().out
    assert status["passed"] and "synthetic-refresh" not in printed + json.dumps(status)

    monkeypatch.setenv("MIGRATION_DATABASE_URL_FILE", str(tmp_path / "absent"))
    with pytest.raises(SystemExit) as exit_info:
        catalogue_refresh.main()
    status = json.loads((tmp_path / "catalogue-status.json").read_text())
    assert exit_info.value.code == 1 and status["error_type"] == "FileNotFoundError"
