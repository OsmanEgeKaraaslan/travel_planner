"""Prove the migration role can bootstrap a new isolated database."""

import json
import os
import uuid

from alembic import command
from alembic.config import Config
from app import release_ops as ops
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

if os.environ.get("BATCH5_REHEARSAL") != "true":
    raise ValueError("Migration drills require the isolated rehearsal override")

admin = ops.connection_url("ADMIN")
name = "travel_migrations_" + uuid.uuid4().hex[:10] + "_test"
with ops.connect(admin) as db:
    db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def target(url):
    return make_conninfo(**(conninfo_to_dict(url) | {"dbname": name}))


roles = {purpose: target(ops.connection_url(purpose)) for purpose in ops.ROLES}
ops.initialize(target(admin), roles)
values = conninfo_to_dict(roles["MIGRATION"])
# Alembic accepts a SQLAlchemy URL; use its renderer to quote generated secrets.
from sqlalchemy.engine import URL

os.environ["DATABASE_URL"] = URL.create(
    "postgresql+psycopg",
    username=values["user"],
    password=values["password"],
    host=values["host"],
    port=int(values["port"]),
    database=values["dbname"],
).render_as_string(hide_password=False)
command.upgrade(Config("alembic.ini"), "head")
ops.grant_runtime(target(admin))
with ops.connect(roles["RUNTIME"]) as db:
    assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
        "0006_execution",
    )
    assert (
        db.execute(
            "SELECT count(*) FROM graph_checkpoints.checkpoint_migrations"
        ).fetchone()[0]
        > 0
    )
print(json.dumps({"fresh_restricted_migration": True, "schema": "0006_execution"}))
