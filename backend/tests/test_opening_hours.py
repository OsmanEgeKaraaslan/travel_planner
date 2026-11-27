"""OpenStreetMap opening hours: fetch, match by Wikidata ID, store, and reuse. Offline."""

from datetime import UTC, date, datetime, time, timedelta

import httpx
import pytest
from ingestion_fixtures import FixtureEncoder, FixtureSource
from sqlalchemy import select

from app.ingestion import hours
from app.ingestion.contracts import IngestionConfig, SourceFailure
from app.ingestion.pipeline import Pipeline
from app.knowledge import SourceRecord
from app.models import Place
from app.planning_facts import normalize_hours

pytestmark = pytest.mark.integration


def element(qid, value, kind="way", number=7):
    return {"type": kind, "id": number, "tags": {"wikidata": qid, "opening_hours": value}}


def test_fetch_keeps_only_well_formed_tagged_elements():
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(
            200,
            json={
                "elements": [
                    element("Q900001", "Mo-Su 10:00-17:00"),
                    element("not-a-qid", "Mo 10:00-17:00"),
                    element("Q900002", "x" * 501),
                    element("Q900003", "Mo 10:00-17:00", kind="area"),
                    {"type": "node", "id": 3, "tags": {"wikidata": "Q900004"}},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    rows = hours.fetch(client)
    assert rows == [
        {
            "qid": "Q900001",
            "hours": "Mo-Su 10:00-17:00",
            "url": "https://www.openstreetmap.org/way/7",
        }
    ]
    body = sent[0].content.decode()
    assert "bbox%3A51.28%2C-0.51%2C51.7%2C0.34" in body  # the reviewed London scope only
    pauses = []
    statuses = iter([502, 200])
    flaky = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(next(statuses), json={"elements": []})
        )
    )
    assert hours.fetch(flaky, sleep=pauses.append) == [] and pauses == [30]
    failing = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(SourceFailure, match="429"):
        hours.fetch(failing, sleep=pauses.append)
    assert pauses == [30, 30, 60]


def test_hours_are_stored_by_wikidata_id_and_refreshed(db):
    config = IngestionConfig(user_agent="SyntheticHoursTests/1.0 (offline fixtures)")
    Pipeline(db, config, FixtureSource(config), FixtureEncoder()).execute()
    with db() as session:
        place_id = session.scalar(
            select(SourceRecord.place_id).where(
                SourceRecord.provider == "wikidata", SourceRecord.external_id == "Q900001"
            )
        )
    assert place_id is not None
    rows = [
        {
            "qid": "Q900001",
            "hours": "Sa-Th 10:00-17:00; Fr 10:00-20:30",
            "url": "https://www.openstreetmap.org/way/7",
        },
        {
            "qid": "Q999999",
            "hours": "Mo 10:00-11:00",
            "url": "https://www.openstreetmap.org/node/1",
        },
    ]
    now = datetime(2026, 11, 27, tzinfo=UTC)
    assert hours.apply(db, rows, now) == {
        "elements": 2,
        "places_with_hours": 1,
        "conflicting": 0,
    }
    with db() as session:
        stored = session.get(Place, place_id).opening_hours
    assert stored["value"] == ["Sa-Th 10:00-17:00; Fr 10:00-20:30"]
    assert stored["licence"] == "ODbL-1.0"
    fact = hours.stored_fact(stored, now)
    friday = normalize_hours(fact, [date(2026, 12, 18)])
    assert friday.evidence == "provider_reported"
    assert friday.weekly[4][0].end == time(20, 30)
    assert friday.citations == ["https://www.openstreetmap.org/way/7"]
    # Stale hours are not used; an element that lost its tag clears the place.
    assert hours.stored_fact(stored, now + timedelta(days=121)) is None
    hours.apply(db, [], now)
    with db() as session:
        assert session.get(Place, place_id).opening_hours is None


def test_two_different_values_for_one_place_stay_unknown(db):
    config = IngestionConfig(user_agent="SyntheticHoursTests/1.0 (offline fixtures)")
    Pipeline(db, config, FixtureSource(config), FixtureEncoder()).execute()
    rows = [
        {
            "qid": "Q900001",
            "hours": "Mo-Su 10:00-17:00",
            "url": "https://www.openstreetmap.org/way/7",
        },
        {
            "qid": "Q900001",
            "hours": "Mo-Su 09:00-18:00",
            "url": "https://www.openstreetmap.org/node/8",
        },
    ]
    assert hours.apply(db, rows)["conflicting"] == 1
    with db() as session:
        stored = session.scalar(select(Place.opening_hours).where(Place.opening_hours.is_not(None)))
    assert normalize_hours(hours.stored_fact(stored)).evidence == "unknown"
