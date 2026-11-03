"""Verify database release controls only inside the isolated Batch 5 rehearsal."""

import base64
import json
import os
import time
import uuid
from pathlib import Path

import psycopg
from app import release_ops as ops
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def fingerprint(url):
    result = {}
    with ops.connect(url) as db:
        tables = db.execute(
            "SELECT schemaname,tablename FROM pg_tables WHERE schemaname IN ('public','graph_checkpoints') ORDER BY 1,2"
        ).fetchall()
        for schema, table in tables:
            query = sql.SQL(
                "SELECT count(*),md5(coalesce(string_agg(row_hash,'' ORDER BY row_hash),'')) FROM (SELECT md5(to_jsonb(t)::text) row_hash FROM {}.{} t) rows"
            ).format(sql.Identifier(schema), sql.Identifier(table))
            result[schema + "." + table] = list(db.execute(query).fetchone())
    return result


def denied(url, statement):
    with ops.connect(url) as db:
        try:
            with db.transaction():
                db.execute(statement)
                raise AssertionError("Restricted operation unexpectedly allowed")
        except psycopg.errors.InsufficientPrivilege:
            return True


def main():
    if os.environ.get("BATCH5_REHEARSAL") != "true":
        raise ValueError("Database drills require the isolated rehearsal override")
    admin = ops.connection_url("ADMIN")
    runtime = ops.connection_url("RUNTIME")
    backup = ops.connection_url("BACKUP")
    with ops.connect(admin) as db:
        name = db.execute("SELECT current_database()").fetchone()[0]
        if name != "travel":
            raise ValueError("Unexpected rehearsal source database")
    before = fingerprint(admin)
    checks = {
        "runtime_ddl_denied": denied(
            runtime, "CREATE TABLE public.forbidden_release_probe (id integer)"
        ),
        "runtime_catalogue_write_denied": denied(
            runtime, "UPDATE public.places SET name=name WHERE false"
        ),
        "runtime_ledger_update_denied": denied(
            runtime, "DELETE FROM public.usage_ledger WHERE false"
        ),
        "runtime_versions_delete_denied": denied(
            runtime, "DELETE FROM public.itinerary_versions WHERE false"
        ),
        "backup_write_denied": denied(
            backup, "DELETE FROM public.principals WHERE false"
        ),
    }
    suffix = uuid.uuid4().hex[:10]
    archive = Path("/backups/restricted-role-roundtrip-" + suffix + ".ctpb")
    key = base64.b64decode(ops.secret("BACKUP_KEY"), validate=True)
    start = time.monotonic()
    backup_result = ops.backup(backup, archive, key)
    backup_seconds = time.monotonic() - start
    target_name = "travel_restore_" + suffix + "_test"
    with ops.connect(admin) as db:
        if db.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (target_name,)
        ).fetchone():
            raise ValueError("Existing restore drill target is preserved")
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_name)))

    def target(url):
        return make_conninfo(**(conninfo_to_dict(url) | {"dbname": target_name}))

    target_admin = target(admin)
    ops.initialize(
        target_admin,
        {purpose: target(ops.connection_url(purpose)) for purpose in ops.ROLES},
    )
    start = time.monotonic()
    restored = ops.restore(archive, target_admin, key)
    restore_seconds = time.monotonic() - start
    after = fingerprint(target_admin)
    assert before == after, "Restored table fingerprints differ"
    with ops.connect(target_admin) as db:
        assert db.execute(
            "SELECT enabled FROM runtime_controls WHERE name='live_enabled'"
        ).fetchone() in (None, (False,))
    result = {
        "role_checks": checks,
        "roundtrip_equal": True,
        "tables_compared": len(before),
        "fingerprints": before,
        "backup": backup_result,
        "restore": restored,
        "backup_seconds": round(backup_seconds, 3),
        "restore_seconds": round(restore_seconds, 3),
    }
    Path("/backups/database-verification.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in result.items() if k != "fingerprints"}))


if __name__ == "__main__":
    main()
