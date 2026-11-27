import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import DestinationPlace, Place

pytestmark = pytest.mark.integration


def test_migration_and_pgvector(database):
    engine, _ = database
    config = Config("alembic.ini")
    command.check(config)
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0008_opening_hours"
        )
        assert connection.scalar(text("SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector")) == 1


@pytest.mark.parametrize(
    "values",
    [
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": 181},
        {"latitude": 1, "longitude": None},
        {"status": "active", "latitude": None, "longitude": None},
        {"status": "invalid"},
    ],
)
def test_database_checks(db, values):
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.add(Place(name="Synthetic fixture", primary_category="museum", **values))
        connection.flush()


def test_foreign_key(db):
    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.add(DestinationPlace(destination_id=uuid.uuid4(), place_id=uuid.uuid4()))
        connection.flush()
