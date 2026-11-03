#!/usr/bin/env python3
"""Host monitor for the single-VPS release. Standard library only; run by a systemd timer.

Checks public readiness, TLS expiry, disk, memory, container health/OOM/restarts,
backup age and the read-only database checks (``ops check``). Alerts on status changes
and repeats unresolved problems every few hours. Messages contain check names and
numbers only: never URLs with credentials, cookies, user content or raw errors.
Install only after deployment approval; see docs/MONITORING.md.
"""

import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

RANK = {"ok": 0, "warn": 1, "critical": 2}
SERVICES = ("db", "api", "caddy")
REMIND_SECONDS = 6 * 3600
Check = dict[str, Any]


def check(name: str, status: str, value: Any, detail: str) -> Check:
    return {"name": name, "status": status, "value": value, "detail": detail}


def threshold(
    value: float, warn: float, critical: float, higher_is_worse: bool = True
) -> str:
    if not higher_is_worse:
        value, warn, critical = -value, -warn, -critical
    return "critical" if value >= critical else "warn" if value >= warn else "ok"


def http_ready(origin: str, timeout: float = 10) -> Check:
    try:
        with urllib.request.urlopen(
            origin.rstrip("/") + "/health/ready", timeout=timeout
        ) as r:
            body = json.loads(r.read(4096))
            ok = r.status == 200 and body.get("status") == "ready"
    except Exception as exc:  # noqa: BLE001 - the exception type is the useful signal
        return check("http_ready", "critical", None, type(exc).__name__)
    return check("http_ready", "ok" if ok else "critical", ok, "public /health/ready")


def tls_days(origin: str, now: datetime, timeout: float = 10) -> Check:
    host = urlsplit(origin).hostname or ""
    port = urlsplit(origin).port or 443
    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            certificate = tls.getpeercert() or {}
        expires = ssl.cert_time_to_seconds(str(certificate["notAfter"]))
    except Exception as exc:  # noqa: BLE001
        return check("tls_days", "critical", None, type(exc).__name__)
    days = int((expires - now.timestamp()) // 86400)
    return check("tls_days", threshold(days, 21, 7, False), days, "days until expiry")


def disk(path: str) -> Check:
    usage = shutil.disk_usage(path)
    ratio = usage.used / usage.total
    return check(
        f"disk:{path}", threshold(ratio, 0.8, 0.9), round(ratio, 3), "fraction used"
    )


def memory(meminfo: str) -> Check:
    values = {}
    for line in meminfo.splitlines():
        name, _, rest = line.partition(":")
        if rest.strip():
            values[name] = int(rest.split()[0])
    ratio = values["MemAvailable"] / values["MemTotal"]
    status = threshold(ratio, 0.15, 0.07, False)
    return check("memory_available", status, round(ratio, 3), "fraction available")


def meminfo() -> str:
    return Path("/proc/meminfo").read_text(encoding="utf-8")


def containers(
    inspected: list[dict[str, Any]], previous_restarts: dict[str, int]
) -> tuple[list[Check], dict[str, int]]:
    found = {
        item.get("Config", {}).get("Labels", {}).get("com.docker.compose.service"): item
        for item in inspected
    }
    results, restarts = [], {}
    for service in SERVICES:
        item = found.get(service)
        if item is None:
            results.append(check(f"container:{service}", "critical", None, "not found"))
            continue
        state = item.get("State", {})
        count = int(item.get("RestartCount", 0))
        restarts[service] = count
        health = state.get("Health", {}).get("Status", "none")
        problems = []
        if state.get("Status") != "running":
            problems.append(f"state {state.get('Status')}")
        if health not in {"healthy", "none"}:
            problems.append(f"health {health}")
        if state.get("OOMKilled"):
            problems.append("OOM killed")
        if count > previous_restarts.get(service, count):
            problems.append(f"restarted {count - previous_restarts[service]}x")
        # A restart that came back healthy is worth a warning, not a page.
        severe = [p for p in problems if not p.startswith("restarted")]
        status = "critical" if severe else "warn" if problems else "ok"
        results.append(
            check(f"container:{service}", status, count, ", ".join(problems) or health)
        )
    return results, restarts


def backup_age(directory: Path, now: float, max_hours: float) -> Check:
    archives = sorted(directory.glob("*.ctpb"), key=lambda p: p.stat().st_mtime)
    if not archives:
        return check("backup_age_hours", "critical", None, "no encrypted backup found")
    hours = (now - archives[-1].stat().st_mtime) / 3600
    status = "critical" if hours > max_hours else "ok"
    return check("backup_age_hours", status, round(hours, 1), f"limit {max_hours} h")


def offsite_age(state_file: Path, now: float, max_hours: float) -> Check:
    """Age of the newest archive verified offsite, from its UTC name (offsite.py)."""
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        stamp = datetime.strptime(
            str(state["newest_offsite"]), "travel-%Y%m%dT%H%M%SZ.ctpb"
        ).replace(tzinfo=UTC)
    except (OSError, ValueError, KeyError, TypeError):
        return check("offsite_age_hours", "critical", None, "no verified offsite copy")
    hours = (now - stamp.timestamp()) / 3600
    status = "critical" if hours > max_hours else "ok"
    return check("offsite_age_hours", status, round(hours, 1), f"limit {max_hours} h")


def catalogue_refresh(status_file: Path, now: float, max_days: float) -> Check:
    """Last monthly refresh (app.catalogue_refresh). A failure degrades quality, not uptime."""
    name = "catalogue_refresh"
    try:
        status = json.loads(status_file.read_text(encoding="utf-8"))
        finished = datetime.fromisoformat(str(status["finished_at"])).timestamp()
    except (OSError, ValueError, KeyError, TypeError):
        return check(name, "warn", None, "no refresh recorded")
    days = round((now - finished) / 86400, 1)
    if not status.get("passed"):
        reason = status.get("error_type") or (
            "retrieval gates failed"
            if status.get("ingest_exit") in (0, 2)
            else "ingestion failed"
        )
        return check(name, "warn", days, f"last refresh failed: {reason}")
    status_name = "warn" if days > max_days else "ok"
    return check(
        name, status_name, days, f"days since a passing refresh, limit {max_days}"
    )


def transitions(
    previous: dict[str, Any], current: list[Check], now: float
) -> tuple[list[Check], list[str], dict[str, Any]]:
    """Return (problems to alert, recovered names, new state)."""
    before: dict[str, str] = previous.get("statuses", {})
    reminded: float = previous.get("reminded_at", 0.0)
    statuses = {item["name"]: item["status"] for item in current}
    changed = [
        i
        for i in current
        if i["status"] != "ok" and before.get(i["name"]) != i["status"]
    ]
    recovered = [
        n for n, s in statuses.items() if s == "ok" and before.get(n, "ok") != "ok"
    ]
    unresolved = [i for i in current if i["status"] != "ok"]
    alert = changed
    if not changed and unresolved and now - reminded >= REMIND_SECONDS:
        alert = unresolved
    state = {
        "statuses": statuses,
        "restarts": previous.get("restarts", {}),
        "reminded_at": now if alert else reminded,
    }
    return alert, recovered, state


def message(host: str, alert: list[Check], recovered: list[str]) -> str:
    lines = [
        f"[{item['status'].upper()}] {item['name']}: {item['value']} ({item['detail']})"
        for item in sorted(alert, key=lambda i: -RANK[i["status"]])
    ]
    if recovered:
        lines.append("Recovered: " + ", ".join(sorted(recovered)))
    return f"travel monitor on {host}\n" + "\n".join(lines)


def payload(style: str, text: str) -> tuple[bytes, dict[str, str]]:
    if style == "ntfy":
        return text.encode(), {
            "Title": "Travel planner alert",
            "Content-Type": "text/plain",
        }
    key = {"slack": "text", "discord": "content"}.get(style, "text")
    return json.dumps({key: text}).encode(), {"Content-Type": "application/json"}


def deliver(url: str, style: str, text: str) -> None:
    if urlsplit(url).scheme != "https":
        raise ValueError("Alert webhook must use HTTPS")
    body, headers = payload(style, text)
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read(1024)


def read_secret(path: str | None) -> str | None:
    if not path:
        return None
    value = Path(path).read_text(encoding="utf-8").strip()
    return value or None


def database(compose: list[str]) -> list[Check]:
    try:
        done = subprocess.run(
            [*compose, "--profile", "operations", "run", "--rm", "-T", "ops", "check"],
            capture_output=True,
            timeout=120,
            check=False,
        )
        lines = done.stdout.decode().strip().splitlines()
        result = json.loads(lines[-1]) if lines else {}
    except Exception as exc:  # noqa: BLE001
        return [check("database_checks", "critical", None, type(exc).__name__)]
    if done.returncode or "checks" not in result:
        return [
            check(
                "database_checks", "critical", None, result.get("error_type", "failed")
            )
        ]
    return list(result["checks"])


def inspect(project: str) -> list[dict[str, Any]]:
    ids = (
        subprocess.run(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                f"label=com.docker.compose.project={project}",
            ],
            capture_output=True,
            timeout=30,
            check=True,
        )
        .stdout.decode()
        .split()
    )
    if not ids:
        return []
    raw = subprocess.run(
        ["docker", "inspect", *ids], capture_output=True, timeout=30, check=True
    ).stdout
    return list(json.loads(raw))


def run(env: dict[str, str], send: Callable[[str], None] | None = None) -> int:
    origin = env["PUBLIC_ORIGIN"]
    project = env.get("COMPOSE_PROJECT", "travel")
    compose = [
        "docker",
        "compose",
        "--env-file",
        env["RELEASE_ENV_FILE"],
        "-p",
        project,
        "-f",
        env["COMPOSE_FILE"],
    ]
    state_path = Path(env.get("STATE_FILE", "/var/lib/travel-monitor/state.json"))
    try:
        previous = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    now = datetime.now(UTC)
    results = [http_ready(origin), tls_days(origin, now)]
    for path in env.get("DISK_PATHS", "/,/var/lib/docker").split(","):
        if Path(path).exists():
            results.append(disk(path))
    results.append(memory(meminfo()))
    try:
        found, restarts = containers(inspect(project), previous.get("restarts", {}))
        results += found
    except Exception as exc:  # noqa: BLE001
        results.append(check("containers", "critical", None, type(exc).__name__))
        restarts = previous.get("restarts", {})
    if env.get("BACKUP_REQUIRED", "true") == "true":
        hours = float(env.get("BACKUP_MAX_AGE_HOURS", "26"))
        results.append(backup_age(Path(env["BACKUP_DIR"]), time.time(), hours))
    if env.get("OFFSITE_REQUIRED", "true") == "true":
        hours = float(env.get("OFFSITE_MAX_AGE_HOURS", "26"))
        state_file = Path(
            env.get("OFFSITE_STATE", "/var/lib/travel-offsite/state.json")
        )
        results.append(offsite_age(state_file, time.time(), hours))
    if env.get("CATALOGUE_REQUIRED", "true") == "true":
        days = float(env.get("CATALOGUE_MAX_AGE_DAYS", "40"))
        status_file = Path(
            env.get("CATALOGUE_STATUS", "/srv/travel/catalogue/catalogue-status.json")
        )
        results.append(catalogue_refresh(status_file, time.time(), days))
    results += database(compose)

    alert, recovered, state = transitions(previous, results, time.time())
    state["restarts"] = restarts
    if send is None:
        webhook = read_secret(env.get("ALERT_WEBHOOK_FILE"))
        style = env.get("ALERT_FORMAT", "ntfy")
        send = (lambda text: deliver(webhook, style, text)) if webhook else None
    delivered = None
    if (alert or recovered) and send:
        try:
            send(message(urlsplit(origin).hostname or "host", alert, recovered))
            delivered = True
        except Exception:  # noqa: BLE001 - keep state so the alert is retried
            delivered = False
            state = previous | {"restarts": restarts}
    worst = max((RANK[item["status"]] for item in results), default=0)
    heartbeat = read_secret(env.get("HEARTBEAT_URL_FILE"))
    if heartbeat:
        # healthchecks.io convention: /fail marks the check down without waiting.
        target = heartbeat.rstrip("/") + ("/fail" if worst == 2 else "")
        # The heartbeat service alerts on silence, so a failed ping needs no handling.
        with suppress(Exception):
            urllib.request.urlopen(target, timeout=10).close()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = state_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(state_path)
    print(
        json.dumps(
            {
                "worst": worst,
                "alerted": len(alert),
                "delivered": delivered,
                "checks": results,
            }
        )
    )
    return 1 if worst == 2 else 0


if __name__ == "__main__":
    sys.exit(run(dict(os.environ)))
