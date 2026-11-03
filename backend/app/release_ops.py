"""Offline deployment maintenance. Never enabled as a model tool or HTTP endpoint."""

import argparse
import base64
import json
import os
import re
import subprocess
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO, cast

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

WRITE_TABLES = (
    "principals",
    "sessions",
    "drafts",
    "budget_accounts",
    "usage_reservations",
    "reservation_allocations",
    "usage_dispatches",
    "dispatch_exposures",
    "runtime_controls",
    "conversations",
    "agent_runs",
    "conversation_messages",
    "run_events",
    "tool_executions",
    "provider_minute_usage",
    "plan_proposals",
    "itineraries",
    "mutation_reviews",
)
APPEND_TABLES = ("usage_ledger", "itinerary_versions")
ROLES = {"MIGRATION": "travel_migrate", "RUNTIME": "travel_runtime", "BACKUP": "travel_backup"}


def secret(name: str) -> str:
    path = Path(os.environ[name + "_FILE"])
    data = path.read_bytes()
    if not 1 <= len(data) <= 4096:
        raise ValueError("Invalid secret length")
    return data.decode().strip()


def connection_url(name: str) -> str:
    return secret(name + "_DATABASE_URL").replace("postgresql+psycopg:", "postgresql:", 1)


def client_env(url: str) -> dict[str, str]:
    values = conninfo_to_dict(url)
    result = dict(os.environ)
    for key, variable in {
        "host": "PGHOST",
        "port": "PGPORT",
        "user": "PGUSER",
        "password": "PGPASSWORD",
        "dbname": "PGDATABASE",
    }.items():
        if key in values and values[key] is not None:
            result[variable] = str(values[key])
    result["PGCONNECT_TIMEOUT"] = "5"
    return result


def connect(url: str) -> psycopg.Connection[Any]:
    return psycopg.connect(url, autocommit=True, connect_timeout=5)


def watchdog(process: subprocess.Popen[Any]) -> threading.Timer:
    """Bound blocked pipe reads/writes too, not only wait() after streaming."""
    timer = threading.Timer(180, process.kill)
    timer.daemon = True
    timer.start()
    return timer


def require_empty(db: psycopg.Connection[Any]) -> None:
    row = db.execute(
        "SELECT count(*) FROM pg_tables WHERE schemaname IN ('public','graph_checkpoints')"
    ).fetchone()
    assert row is not None
    if row[0]:
        raise ValueError(
            "Restore/bootstrap target must be empty; existing data is never overwritten"
        )


def initialize(admin_url: str, role_urls: dict[str, str]) -> dict[str, Any]:
    admin = conninfo_to_dict(admin_url)
    with connect(admin_url) as db:
        require_empty(db)
        for purpose, name in ROLES.items():
            target = conninfo_to_dict(role_urls[purpose])
            if (
                target.get("user") != name
                or not isinstance(target.get("password"), str)
                or len(str(target["password"])) < 32
            ):
                raise ValueError("Invalid maintenance role credentials")
            if any(
                target.get(k, "5432" if k == "port" else "")
                != admin.get(k, "5432" if k == "port" else "")
                for k in ("host", "port", "dbname")
            ):
                raise ValueError("Roles must refer to the same target database")
            existing = db.execute(
                "SELECT rolsuper,rolcreatedb,rolcreaterole,rolinherit,rolreplication,rolbypassrls "
                "FROM pg_roles WHERE rolname=%s",
                (name,),
            ).fetchone()
            if existing:
                if (
                    any(existing)
                    or db.execute(
                        "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member "
                        "WHERE r.rolname=%s",
                        (name,),
                    ).fetchone()
                ):
                    raise ValueError("Existing role has unsafe privileges")
                with connect(role_urls[purpose]) as identity:
                    authenticated = identity.execute("SELECT current_user").fetchone()
                    if not authenticated or authenticated[0] != name:
                        raise ValueError("Existing role credentials do not match")
        with db.transaction():
            for purpose, name in ROLES.items():
                password = conninfo_to_dict(role_urls[purpose])["password"]
                if not db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).fetchone():
                    db.execute(
                        sql.SQL(
                            "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                            "NOINHERIT NOBYPASSRLS"
                        ).format(sql.Identifier(name), sql.Literal(password))
                    )
            db.execute("CREATE EXTENSION IF NOT EXISTS vector")
            db.execute("ALTER SCHEMA public OWNER TO travel_migrate")
            db.execute("CREATE SCHEMA IF NOT EXISTS graph_checkpoints AUTHORIZATION travel_migrate")
            db.execute("REVOKE ALL ON SCHEMA public,graph_checkpoints FROM PUBLIC")
            database = sql.Identifier(str(admin["dbname"]))
            db.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
            db.execute(
                sql.SQL(
                    "GRANT CONNECT ON DATABASE {} TO travel_migrate,travel_runtime,travel_backup"
                ).format(database)
            )
            db.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO travel_migrate").format(database))
            for schema in ("public", "graph_checkpoints"):
                db.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA {} TO travel_runtime,travel_backup").format(
                        sql.Identifier(schema)
                    )
                )
                db.execute(
                    sql.SQL(
                        "ALTER DEFAULT PRIVILEGES FOR ROLE travel_migrate IN SCHEMA {} "
                        "GRANT SELECT ON TABLES TO travel_runtime,travel_backup"
                    ).format(sql.Identifier(schema))
                )
    return {"roles_initialized": 3, "vector_preinstalled": True}


def grant_runtime(admin_url: str) -> dict[str, Any]:
    with connect(admin_url) as db, db.transaction():
        db.execute(
            "GRANT SELECT ON ALL TABLES IN SCHEMA public,graph_checkpoints "
            "TO travel_runtime,travel_backup"
        )
        db.execute(
            "GRANT SELECT ON ALL SEQUENCES IN SCHEMA public,graph_checkpoints TO travel_backup"
        )
        for table in WRITE_TABLES:
            db.execute(
                sql.SQL("GRANT INSERT,UPDATE,DELETE ON TABLE public.{} TO travel_runtime").format(
                    sql.Identifier(table)
                )
            )
        for table in APPEND_TABLES:
            db.execute(
                sql.SQL("GRANT INSERT ON TABLE public.{} TO travel_runtime").format(
                    sql.Identifier(table)
                )
            )
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            db.execute(
                sql.SQL(
                    "GRANT INSERT,UPDATE,DELETE ON TABLE graph_checkpoints.{} TO travel_runtime"
                ).format(sql.Identifier(table))
            )
        db.execute("UPDATE runtime_controls SET enabled=false WHERE name='live_enabled'")
    return {"runtime_grants_applied": True, "live_switch": False}


def backup(url: str, destination: Path, key: bytes) -> dict[str, Any]:
    from app.release_crypto import encrypt

    part = destination.with_suffix(destination.suffix + ".part")
    if destination.exists():
        raise ValueError("Backup destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    process = subprocess.Popen(
        [
            "pg_dump",
            "--format=custom",
            "--lock-wait-timeout=5s",
            "--no-owner",
            "--no-acl",
            "--schema=public",
            "--schema=graph_checkpoints",
        ],
        env=client_env(url),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    timer = watchdog(process)
    created = False
    try:
        with part.open("xb") as output:
            created = True
            os.chmod(part, 0o600)
            assert process.stdout
            size = encrypt(cast(BinaryIO, process.stdout), output, key)
            output.flush()
            os.fsync(output.fileno())
        if process.wait(timeout=30):
            raise ValueError("Database dump failed")
        # Publish only a complete authenticated archive; refuse replacement.
        if destination.exists():
            raise ValueError("Backup destination appeared during dump")
        os.link(part, destination)  # Atomic no-replace publication on the same filesystem.
        part.unlink()
        return {"encrypted": True, "plaintext_bytes": size, "format": "AES-256-GCM-v1"}
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.wait()
        if created and part.exists():
            part.unlink()  # Only the exact partial file created by this invocation.


def restore(archive: Path, admin_url: str, key: bytes) -> dict[str, Any]:
    from app.release_crypto import authenticated_snapshot, plaintext

    with (
        archive.open("rb") as source,
        authenticated_snapshot(source, key, archive.parent) as snapshot,
    ):
        # Authentication happens before any destination-side action.
        with connect(admin_url) as db:
            require_empty(db)
        env = client_env(admin_url)
        with tempfile.TemporaryFile() as listing:
            process = subprocess.Popen(
                ["pg_restore", "--list"],
                env=env,
                stdin=subprocess.PIPE,
                stdout=listing,
                stderr=subprocess.DEVNULL,
            )
            timer = watchdog(process)
            assert process.stdin
            try:
                # --list reads only the archive header/TOC and may close stdin
                # before the authenticated archive's data blocks are consumed.
                try:
                    for block in plaintext(snapshot, key):
                        process.stdin.write(block)
                    process.stdin.close()
                except BrokenPipeError:
                    with suppress(BrokenPipeError):
                        process.stdin.close()
                if process.wait(timeout=30):
                    raise ValueError("Invalid archive contents")
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
                process.wait()
            listing.seek(0)
            content = listing.read(2_000_001)
            if len(content) > 2_000_000:
                raise ValueError("Archive contents list exceeds limit")
            lines = content.decode().splitlines()
        # Schemas/pgvector were created by the administrator, not by the runtime.
        selected = [
            line
            for line in lines
            if not re.search(r"; \d+ \d+ (?:SCHEMA |EXTENSION |COMMENT - EXTENSION )", line)
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".toc", delete=False) as toc:
            toc.write("\n".join(selected) + "\n")
            toc_path = Path(toc.name)
        try:
            process = subprocess.Popen(
                [
                    "pg_restore",
                    "--dbname",
                    env["PGDATABASE"],
                    "--single-transaction",
                    "--exit-on-error",
                    "--no-owner",
                    "--no-acl",
                    "--role=travel_migrate",
                    "--use-list",
                    str(toc_path),
                ],
                env=env,
                stdin=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            timer = watchdog(process)
            assert process.stdin
            try:
                for block in plaintext(snapshot, key):
                    process.stdin.write(block)
                process.stdin.close()
                if process.wait(timeout=120):
                    raise ValueError("Restore failed; target transaction rolled back")
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
                process.wait()
        finally:
            toc_path.unlink()
    grant_runtime(admin_url)
    return {"restored": True, "authenticated_before_write": True, "live_switch": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=["initialize", "migrate", "grants", "backup", "restore", "purge", "check"],
    )
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "purge":
            from app.erasure import purge

            # Migration role: the runtime role cannot delete append-only versions.
            result = purge(connection_url("MIGRATION"))
        elif args.command == "check":
            from app.ops_checks import database_checks

            result = {"checks": database_checks(connection_url("BACKUP"))}
        elif args.command == "initialize":
            result = initialize(
                connection_url("ADMIN"), {name: connection_url(name) for name in ROLES}
            )
        elif args.command == "migrate":
            from alembic import command
            from alembic.config import Config

            os.environ["DATABASE_URL"] = connection_url("MIGRATION").replace(
                "postgresql:", "postgresql+psycopg:", 1
            )
            command.upgrade(Config("alembic.ini"), "head")
            result = grant_runtime(connection_url("ADMIN"))
        elif args.command == "grants":
            result = grant_runtime(connection_url("ADMIN"))
        else:
            if args.archive is None:
                parser.error("--archive is required")
            key = base64.b64decode(secret("BACKUP_KEY"), validate=True)
            result = (
                backup(connection_url("BACKUP"), args.archive, key)
                if args.command == "backup"
                else restore(args.archive, connection_url("ADMIN"), key)
            )
        print(json.dumps(result))
    except Exception as exc:
        # Never print URLs, passwords, SQL, payloads or raw driver errors.
        print(
            json.dumps(
                {
                    "code": "MAINTENANCE_FAILED",
                    "operation": args.command,
                    "error_type": type(exc).__name__,
                }
            ),
            flush=True,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
