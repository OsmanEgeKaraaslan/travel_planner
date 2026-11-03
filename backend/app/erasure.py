"""Erase owned content of revoked/expired principals. Offline maintenance only.

The runtime role cannot delete append-only itinerary versions, so this runs under
the migration role from the operations profile. The API's own janitor removes runs,
messages and checkpoints first (``agent_maintenance.purge_revoked``); a principal
that still has runs is skipped until that completes. The opaque principal row stays
because accounting reservations reference it; it holds no user content.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

# Children before parents: versions reference itineraries.
OWNED = ("mutation_reviews", "itinerary_versions", "itineraries", "plan_proposals", "drafts")
ENDED = "(p.revoked_at IS NOT NULL OR p.expires_at <= %(now)s)"
HAS_CONTENT = " OR ".join(
    f"EXISTS (SELECT 1 FROM {table} o WHERE o.principal_id = p.id)"
    for table in (*OWNED, "sessions")
)


def purge(url: str, now: datetime | None = None, limit: int = 500) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    counts = {table: 0 for table in (*OWNED, "sessions")}
    with psycopg.connect(url, connect_timeout=10) as db:
        db.execute("SET statement_timeout = '60s'")
        owners = [
            row[0]
            for row in db.execute(
                f"SELECT p.id FROM principals p WHERE {ENDED} AND ({HAS_CONTENT}) "
                "AND NOT EXISTS (SELECT 1 FROM agent_runs r WHERE r.principal_id = p.id) "
                "ORDER BY p.id LIMIT %(limit)s",
                {"now": now, "limit": limit},
            )
        ]
        for table in (*OWNED, "sessions"):
            counts[table] = db.execute(
                f"DELETE FROM {table} WHERE principal_id = ANY(%(owners)s)", {"owners": owners}
            ).rowcount
        # Unsaved proposals are useless after expiry, whoever owns them.
        expired = db.execute(
            "DELETE FROM plan_proposals WHERE expires_at < %(cutoff)s",
            {"cutoff": now - timedelta(days=1)},
        ).rowcount
    return {"principals_erased": len(owners), "rows": counts, "expired_proposals": expired}


def backlog(db: psycopg.Connection[Any], now: datetime, grace: timedelta) -> int:
    """Ended principals still holding content after the promised erasure window."""
    row = db.execute(
        f"SELECT count(*) FROM principals p WHERE {ENDED} AND ({HAS_CONTENT}) "
        "AND COALESCE(p.revoked_at, p.expires_at) < %(cutoff)s",
        {"now": now, "cutoff": now - grace},
    ).fetchone()
    return int(row[0]) if row else 0
