"""Read-only database health checks for the host monitor. Runs as the backup role.

Each check returns only counts, ratios and states: never identifiers, content or SQL.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg

from app.erasure import backlog

Status = Literal["ok", "warn", "critical"]
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def check(name: str, status: Status, value: Any, detail: str) -> dict[str, Any]:
    return {"name": name, "status": status, "value": value, "detail": detail}


def expected_revision() -> str:
    from alembic.script import ScriptDirectory

    head = ScriptDirectory(str(MIGRATIONS)).get_current_head()
    if head is None:
        raise ValueError("No migration head")
    return head


def level(ratio: float, warn: float, critical: float) -> Status:
    return "critical" if ratio >= critical else "warn" if ratio >= warn else "ok"


def database_checks(url: str, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    results = []
    with psycopg.connect(url, connect_timeout=10) as db:
        db.execute("SET statement_timeout = '15s'")
        db.execute("SET default_transaction_read_only = on")

        def one(query: str, params: dict[str, Any] | None = None) -> Any:
            row = db.execute(query, params or {}).fetchone()
            return row[0] if row else None

        revision, expected = one("SELECT version_num FROM alembic_version"), expected_revision()
        results.append(
            check(
                "schema",
                "ok" if revision == expected else "critical",
                revision,
                f"expected {expected}",
            )
        )

        used, limit = one("SELECT count(*) FROM pg_stat_activity"), one("SHOW max_connections")
        results.append(
            check(
                "db_connections",
                level(used / int(limit), 0.75, 0.9),
                used,
                f"of max {limit}",
            )
        )

        for scope, label in (("global_day", "spend_day"), ("global_month", "spend_month")):
            row = db.execute(
                "SELECT spent, reserved, cap FROM budget_accounts WHERE scope = %(scope)s "
                "AND period_start <= %(now)s AND period_end > %(now)s ORDER BY cap LIMIT 1",
                {"scope": scope, "now": now},
            ).fetchone()
            if row is None or not row[2]:
                results.append(check(label, "ok", 0, "no live spending this period"))
            else:
                ratio = (row[0] + row[1]) / row[2]
                results.append(
                    check(label, level(ratio, 0.8, 0.95), round(ratio, 3), "fraction of cap used")
                )

        stuck = one(
            "SELECT count(*) FROM usage_reservations WHERE state = 'open' "
            "AND lease_expires_at < %(cutoff)s",
            {"cutoff": now - timedelta(minutes=15)},
        )
        results.append(
            check(
                "stuck_reservations",
                "warn" if stuck else "ok",
                stuck,
                "open reservations 15 min past their lease",
            )
        )

        recent = db.execute(
            "SELECT count(*), count(*) FILTER (WHERE status IN ('failed','interrupted')) "
            "FROM agent_runs WHERE finished_at >= %(since)s",
            {"since": now - timedelta(hours=1)},
        ).fetchone()
        total, failed = (recent[0], recent[1]) if recent else (0, 0)
        failing = failed >= 3 and failed / total >= 0.25
        results.append(
            check("failed_runs_hour", "warn" if failing else "ok", failed, f"of {total} runs")
        )

        waiting = backlog(db, now, timedelta(hours=48))
        results.append(
            check(
                "erasure_backlog",
                "warn" if waiting else "ok",
                waiting,
                "ended sessions holding content beyond 48 h",
            )
        )

        fetched = one("SELECT max(fetched_at) FROM source_records")
        age = (now - fetched).days if fetched else None
        results.append(
            check(
                "catalogue_age_days",
                "warn" if age is None or age > 90 else "ok",
                age,
                "days since the newest source record was fetched",
            )
        )
    return results
