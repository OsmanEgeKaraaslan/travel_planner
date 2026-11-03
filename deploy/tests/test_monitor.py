"""Host monitor logic; no Docker, network or real host files."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "monitor.py"
spec = importlib.util.spec_from_file_location("travel_monitor", SOURCE)
assert spec and spec.loader
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)

MEMINFO = "MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: {} kB\n"


def container(service, status="running", health="healthy", oom=False, restarts=0):
    return {
        "Config": {"Labels": {"com.docker.compose.service": service}},
        "State": {"Status": status, "Health": {"Status": health}, "OOMKilled": oom},
        "RestartCount": restarts,
    }


def test_memory_and_disk_thresholds():
    assert monitor.memory(MEMINFO.format(500))["status"] == "ok"
    assert monitor.memory(MEMINFO.format(100))["status"] == "warn"
    assert monitor.memory(MEMINFO.format(50))["status"] == "critical"
    assert monitor.threshold(0.85, 0.8, 0.9) == "warn"
    assert monitor.threshold(5, 21, 7, higher_is_worse=False) == "critical"


def test_containers_report_oom_unhealthy_missing_and_restarts():
    healthy = [container("db"), container("api"), container("caddy", health="none")]
    results, restarts = monitor.containers(healthy, {})
    assert {r["status"] for r in results} == {"ok"}
    assert restarts == {"db": 0, "api": 0, "caddy": 0}

    results, _ = monitor.containers(
        [container("db", oom=True), container("api", restarts=2)], {"api": 1}
    )
    by_name = {r["name"]: r for r in results}
    assert by_name["container:db"]["status"] == "critical"
    assert "OOM" in by_name["container:db"]["detail"]
    assert by_name["container:api"]["status"] == "warn"
    assert by_name["container:caddy"]["status"] == "critical"

    results, _ = monitor.containers([container("api", health="unhealthy")], {})
    assert results[1]["status"] == "critical"


def test_backup_age(tmp_path):
    assert monitor.backup_age(tmp_path, 0, 26)["status"] == "critical"
    archive = tmp_path / "travel-20270101T000000Z.ctpb"
    archive.write_bytes(b"x")
    os.utime(archive, (1000, 1000))
    assert monitor.backup_age(tmp_path, 1000 + 3600, 26)["status"] == "ok"
    assert monitor.backup_age(tmp_path, 1000 + 27 * 3600, 26)["status"] == "critical"


def test_offsite_age_reads_the_newest_verified_archive_name(tmp_path):
    state = tmp_path / "state.json"
    assert monitor.offsite_age(state, 0, 26)["status"] == "critical"
    state.write_text(json.dumps({"newest_offsite": "travel-20270101T000000Z.ctpb"}))
    made = monitor.datetime(2027, 1, 1, tzinfo=monitor.UTC).timestamp()
    assert monitor.offsite_age(state, made + 3600, 26)["value"] == 1.0
    assert monitor.offsite_age(state, made + 27 * 3600, 26)["status"] == "critical"
    state.write_text(json.dumps({"newest_offsite": "other.ctpb"}))
    assert monitor.offsite_age(state, made, 26)["status"] == "critical"


def test_catalogue_refresh_warns_on_failure_age_or_missing_status(tmp_path):
    status = tmp_path / "catalogue-status.json"
    assert monitor.catalogue_refresh(status, 0, 40)["detail"] == "no refresh recorded"
    made = monitor.datetime(2027, 1, 1, tzinfo=monitor.UTC)
    status.write_text(json.dumps({"finished_at": made.isoformat(), "passed": True}))
    assert (
        monitor.catalogue_refresh(status, made.timestamp() + 86400, 40)["status"]
        == "ok"
    )
    late = monitor.catalogue_refresh(status, made.timestamp() + 41 * 86400, 40)
    assert late["status"] == "warn"
    status.write_text(
        json.dumps({"finished_at": made.isoformat(), "passed": False, "ingest_exit": 0})
    )
    failed = monitor.catalogue_refresh(status, made.timestamp(), 40)
    assert failed["status"] == "warn" and "retrieval gates failed" in failed["detail"]


def test_alerts_on_change_reminds_after_six_hours_and_reports_recovery():
    bad = [monitor.check("disk:/", "warn", 0.85, "fraction used")]
    alert, recovered, state = monitor.transitions({}, bad, 100)
    assert [a["name"] for a in alert] == ["disk:/"] and not recovered

    alert, _, state = monitor.transitions(state, bad, 200)
    assert alert == []  # Unchanged problem: no repeat inside the reminder window.

    alert, _, state = monitor.transitions(state, bad, 100 + monitor.REMIND_SECONDS)
    assert len(alert) == 1

    worse = [monitor.check("disk:/", "critical", 0.95, "fraction used")]
    alert, _, state = monitor.transitions(
        state, worse, 100 + monitor.REMIND_SECONDS + 1
    )
    assert alert[0]["status"] == "critical"

    fine = [monitor.check("disk:/", "ok", 0.5, "fraction used")]
    alert, recovered, _ = monitor.transitions(
        state, fine, 100 + monitor.REMIND_SECONDS + 2
    )
    assert alert == [] and recovered == ["disk:/"]


def test_payload_formats_and_https_only_delivery():
    body, headers = monitor.payload("ntfy", "hello")
    assert body == b"hello" and headers["Content-Type"] == "text/plain"
    assert json.loads(monitor.payload("slack", "hi")[0]) == {"text": "hi"}
    assert json.loads(monitor.payload("discord", "hi")[0]) == {"content": "hi"}
    with pytest.raises(ValueError):
        monitor.deliver("http://alerts.invalid/topic", "ntfy", "x")


def stub_host(monkeypatch, checks):
    monkeypatch.setattr(monitor, "http_ready", lambda origin: checks["http"])
    monkeypatch.setattr(
        monitor,
        "tls_days",
        lambda origin, now: monitor.check("tls_days", "ok", 60, "days until expiry"),
    )
    monkeypatch.setattr(monitor, "meminfo", lambda: MEMINFO.format(500))
    monkeypatch.setattr(
        monitor,
        "disk",
        lambda path: monitor.check(f"disk:{path}", "ok", 0.1, "fraction used"),
    )
    monkeypatch.setattr(
        monitor,
        "inspect",
        lambda project: [
            container("db"),
            container("api"),
            container("caddy", health="none"),
        ],
    )
    monkeypatch.setattr(monitor, "database", lambda compose: checks["db"])


def test_run_alerts_once_retries_failed_delivery_and_never_sends_secrets(
    tmp_path, monkeypatch
):
    webhook = tmp_path / "alert_webhook"
    webhook.write_text("https://ntfy.invalid/private-topic-secret\n")
    env = {
        "PUBLIC_ORIGIN": "https://travel.test",
        "RELEASE_ENV_FILE": "/unused",
        "COMPOSE_FILE": "/unused",
        "STATE_FILE": str(tmp_path / "state" / "state.json"),
        "DISK_PATHS": str(tmp_path),
        "BACKUP_REQUIRED": "false",
        "OFFSITE_REQUIRED": "false",
        "CATALOGUE_REQUIRED": "false",
        "ALERT_WEBHOOK_FILE": str(webhook),
    }
    checks = {
        "http": monitor.check("http_ready", "critical", None, "ConnectionRefusedError"),
        "db": [monitor.check("spend_day", "warn", 0.85, "fraction of cap used")],
    }
    stub_host(monkeypatch, checks)
    sent: list[str] = []

    def failing(text):
        raise OSError("webhook down")

    assert monitor.run(env, send=failing) == 1
    assert monitor.run(env, send=sent.append) == 1  # Failed delivery is retried.
    assert len(sent) == 1
    assert "[CRITICAL] http_ready" in sent[0] and "spend_day" in sent[0]
    assert "private-topic-secret" not in sent[0]
    assert monitor.run(env, send=sent.append) == 1
    assert len(sent) == 1  # Unchanged: no repeat inside the reminder window.

    checks["http"] = monitor.check("http_ready", "ok", True, "public /health/ready")
    checks["db"] = [monitor.check("spend_day", "ok", 0.1, "fraction of cap used")]
    assert monitor.run(env, send=sent.append) == 0
    assert "Recovered: http_ready, spend_day" in sent[1]


def test_tls_expiry_parses_the_openssl_certificate_date(monkeypatch):
    class FakeTLS:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def getpeercert(self):
            return {"notAfter": "Jan 11 00:00:00 2027 GMT"}

    class FakeContext:
        def wrap_socket(self, raw, server_hostname):
            assert server_hostname == "travel.test"
            return FakeTLS()

    monkeypatch.setattr(monitor.ssl, "create_default_context", lambda: FakeContext())
    monkeypatch.setattr(
        monitor.socket, "create_connection", lambda address, timeout: FakeTLS()
    )
    now = monitor.datetime(2027, 1, 1, tzinfo=monitor.UTC)
    result = monitor.tls_days("https://travel.test", now)
    assert result["value"] == 10 and result["status"] == "warn"
