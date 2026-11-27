import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.db import create_database


@pytest.fixture(scope="session")
def database() -> Iterator[tuple[Engine, sessionmaker[Session]]]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL required for real PostgreSQL integration tests")
    if not (make_url(url).database or "").endswith("_test"):
        pytest.fail("Refusing destructive fixture: database name must end with _test")
    engine, factory = create_database(url)
    with engine.begin() as db:
        db.execute(text("DROP SCHEMA IF EXISTS graph_checkpoints CASCADE"))
        db.execute(text("DROP SCHEMA public CASCADE"))
        db.execute(text("CREATE SCHEMA public"))
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
        yield engine, factory
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        engine.dispose()


@pytest.fixture
def db(database: tuple[Engine, sessionmaker[Session]]) -> sessionmaker[Session]:
    engine, factory = database
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE graph_checkpoints.checkpoints, graph_checkpoints.checkpoint_blobs, "
                "graph_checkpoints.checkpoint_writes"
            )
        )
        connection.execute(text("UPDATE alembic_version SET version_num='0008_opening_hours'"))
        names = connection.scalars(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                "AND tablename != 'alembic_version'"
            )
        ).all()
        connection.execute(text("TRUNCATE " + ",".join(f'"{name}"' for name in names) + " CASCADE"))
    return factory


pytest_plugins = ["agent_fixtures"]
