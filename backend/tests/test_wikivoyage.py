"""Wikivoyage guide listings: parsing, storage and use as ingestion seeds. Offline."""

import httpx
import pytest
from ingestion_fixtures import FixtureEncoder, FixtureSource
from sqlalchemy import func, select

from app.ingestion import wikivoyage
from app.ingestion.contracts import IngestionConfig
from app.ingestion.pipeline import Pipeline
from app.ingestion.sources import WV_API, Wikimedia
from app.knowledge import GuideListing, SourceRecord

pytestmark = pytest.mark.integration

PAGE = """==See==
* {{see
| name=[[HMS Belfast]] | alt= | url=https://www.iwm.org.uk/visits/hms-belfast
| lat=51.5066 | long=-0.0813 | directions={{station|London Bridge|jubilee}}
| hours=10:00-17:00 | price=£25 | wikidata=Q1584451
| content=A '''Second World War''' cruiser, now a [[museum|museum ship]].<ref>x</ref>
}}
* {{see| name=Far Away Castle | lat=55.0 | long=-3.0 | wikidata=Q123}}
* {{do| name=Thames river cruise | lat=51.507 | long=-0.12 | content=Boat trips.}}
* {{buy| name=Leadenhall Market | lat=51.5128 | long=-0.0835 | wikidata=Q1573035}}
* {{eat| name=Somewhere to eat | wikidata=Q999}}
* {{see| name=Bad id | wikidata=not-a-qid}}
"""


def test_listings_are_parsed_cleaned_and_bounded():
    rows = {r["name"]: r for r in wikivoyage.listings(PAGE)}
    assert set(rows) == {
        "HMS Belfast",
        "Far Away Castle",
        "Thames river cruise",
        "Leadenhall Market",
        "Bad id",
    }  # eat/drink/sleep listings are not read
    belfast = rows["HMS Belfast"]
    assert belfast["qid"] == "Q1584451" and belfast["kind"] == "see"
    assert belfast["description"] == "A Second World War cruiser, now a museum ship."
    assert (belfast["latitude"], belfast["hours"], belfast["price"]) == (
        51.5066,
        "10:00-17:00",
        "£25",
    )
    assert belfast["category"] == "tourist_attraction"
    assert rows["Far Away Castle"]["latitude"] is None  # outside the London scope
    assert rows["Far Away Castle"]["category"] == "castle"
    assert rows["Thames river cruise"]["qid"] is None
    assert rows["Leadenhall Market"]["category"] == "market"
    assert rows["Bad id"]["qid"] is None


def test_category_guess_prefers_specific_phrases():
    assert wikivoyage.guide_category("Abbey Road Studios", "see") == "tourist_attraction"
    assert wikivoyage.guide_category("Westminster Abbey", "see") == "church"
    assert wikivoyage.guide_category("Carnaby Street", "buy") == "street"
    assert wikivoyage.guide_category("Some shop", "buy") == "street"


def test_fetch_reads_each_resolved_page_once():
    calls = []

    def handler(request):
        params = dict(request.url.params)
        calls.append(params)
        assert str(request.url).startswith(WV_API)
        if params.get("list") == "allpages":
            pages = [{"title": "London/Bankside"}, {"title": "London/bankside"}]
            return httpx.Response(200, json={"query": {"allpages": pages}})
        title = "London" if params["page"] == "London" else "London/Bankside"
        text = PAGE if title != "London" else ""
        return httpx.Response(200, json={"parse": {"title": title, "revid": 7, "wikitext": text}})

    config = IngestionConfig(user_agent="SyntheticGuideTests/1.0 (offline fixtures)")
    source = Wikimedia(
        config, client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None
    )
    rows = wikivoyage.fetch(source)
    assert {r["page"] for r in rows} == {"London/Bankside"}  # the alias is read once
    assert len(rows) == 5 and rows[0]["revision"] == "7"


def test_listed_places_seed_ingestion_and_mark_catalogue_places(service, db):
    config = IngestionConfig(user_agent="SyntheticGuideTests/1.0 (offline fixtures)")
    pipeline = Pipeline(db, config, FixtureSource(config), FixtureEncoder())
    pipeline.execute()
    with db() as session:
        known = session.scalar(
            select(SourceRecord.place_id).where(SourceRecord.external_id == "Q900001")
        )
    rows = [{**r, "page": "London/Bankside", "revision": "7"} for r in wikivoyage.listings(PAGE)]
    rows.append(
        {
            "kind": "see",
            "name": "Synthetic Museum",
            "qid": "Q900001",
            "latitude": 51.5,
            "longitude": -0.1,
            "description": None,
            "hours": None,
            "price": None,
            "url": None,
            "category": "museum",
            "page": "London/Bankside",
            "revision": "7",
        }
    )
    assert wikivoyage.store(db, rows) == {"pages": 1, "listings": 6, "with_wikidata": 4}
    assert service.trip.guide_notes([str(known)]) == {str(known): "see"}
    # A refresh replaces the listings rather than adding to them.
    wikivoyage.store(db, rows[-1:])
    with db() as session:
        assert session.scalar(select(func.count()).select_from(GuideListing)) == 1
    wikivoyage.store(db, rows)
    requested: list[str] = []
    entities = pipeline.source.entities

    def recording(ids, **kwargs):
        requested.extend(ids)
        return entities(ids, **kwargs)

    pipeline.source.entities = recording
    pipeline.execute()
    # In scope, see/do, with a Wikidata ID: checked like any discovered place.
    assert "Q1584451" in requested
    assert "Q123" not in requested  # outside London
    # Markets are "buy" listings (Leadenhall, Brick Lane): they seed ingestion too.
    assert "Q1573035" in requested


def test_things_to_do_are_suggested_near_each_days_stops(service, db):
    from datetime import UTC, datetime

    from app.trip_contracts import TripRequest

    def listing(name, lat, lon, content, page="London/Synthetic"):
        return GuideListing(
            page=page,
            revision="1",
            kind="do",
            name=name,
            category="tourist_attraction",
            latitude=lat,
            longitude=lon,
            description=content,
            licence="CC BY-SA 4.0",
            retrieved_at=datetime.now(UTC),
        )

    with db.begin() as session:
        session.add_all(
            [
                listing(
                    "Riverside jazz boat", 51.5005, -0.1200, "Evening jazz cruise on the river."
                ),
                listing(
                    "Dickens walking tour", 51.5010, -0.1210, "Guided walk through Dickens' London."
                ),
                listing("City Sports Centre", 51.5001, -0.1201, "Gym and squash courts."),
                listing("Riverside jazz boat", 51.5005, -0.12, "Second page.", page="London/Other"),
                listing("Odeon riverside", 51.5002, -0.1202, "Big cinema with Dickens films."),
                listing("Garrick Theatre", 51.5003, -0.1203, "Dickens musicals."),
                listing("Lyceum Theatre", 51.5004, -0.1204, "Dickens show."),
                listing("Far away tour", 51.4000, -0.3000, "A walk somewhere else."),
            ]
        )
    snapshot = {
        "candidates": [{"id": "p1", "latitude": 51.5, "longitude": -0.12}],
        "days": [
            {
                "date": "2026-12-18",
                "items": [{"kind": "visit", "place_id": "p1", "name": "Big Ben"}],
            }
        ],
    }
    request = TripRequest.model_validate({"intent": "plan", "interests": ["Dickens"]})
    ideas = service.trip.experiences(snapshot, request)
    # Interest first; one show a day; no cinema; a listing on two pages counts once.
    assert [i["name"] for i in ideas] == ["Garrick Theatre", "Dickens walking tour"]
    assert ideas[1]["near"] == "Big Ben" and ideas[1]["distance_m"] < 200
    assert ideas[0]["source"] == "https://en.wikivoyage.org/wiki/London/Synthetic"
    assert "CC BY-SA" in ideas[0]["attribution"]
