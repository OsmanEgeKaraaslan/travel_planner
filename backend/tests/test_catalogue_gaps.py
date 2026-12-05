"""Resolving names plans asked for into Wikidata places (synthetic fixtures only)."""

from datetime import UTC, datetime

import pytest
from agent_fixtures import actor
from ingestion_fixtures import entity

from app.ingestion import gaps

pytestmark = pytest.mark.integration


class SearchSource:
    """Wikidata search and entity reads from fixtures; no network."""

    def __init__(self, results, entities):
        self.results, self.records, self.calls = results, entities, []

    def get(self, endpoint, params):
        assert endpoint == gaps.WD_API and params["action"] == "wbsearchentities"
        self.calls.append(params["search"])
        return {"search": self.results.get(params["search"], [])}

    def entities(self, ids):
        return {i: self.records[i] for i in ids if i in self.records}


def place(qid, latitude=51.5, longitude=-0.12, types=("Q37654",)):
    record = entity(qid=qid)
    record["claims"]["P625"][0]["mainsnak"]["datavalue"]["value"].update(
        latitude=latitude, longitude=longitude
    )
    record["claims"]["P31"] = [
        {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": t}}}} for t in types
    ]
    return record


def hit(qid, label, match=None, description=""):
    return {
        "id": qid,
        "label": label,
        "description": description,
        "match": {"text": match or label},
    }


def test_a_name_resolves_only_to_a_matching_london_place():
    source = SearchSource(
        {
            # The label is odd but an alias is the name (live: Camden Market).
            "Camden Market": [hit("Q900201", "Camden Davidet", "Camden Market")],
            # Same name, outside London: not taken.
            "South Bank": [hit("Q900202", "South Bank"), hit("Q900203", "South Bank")],
            # A different name entirely is never taken.
            "Sky Garden": [hit("Q900204", "Sky Garden video game", "Sky Garden game")],
        },
        {
            "Q900201": place("Q900201"),
            "Q900202": place("Q900202", latitude=54.57, longitude=-1.17),
            "Q900203": place("Q900203", types=("Q2755753",)),
            "Q900204": place("Q900204"),
        },
    )
    camden = gaps.resolve(source, {"name": "Camden Market", "source": "plan"})
    assert camden == {
        "qid": "Q900201",
        "category": "market",
        "name": "Camden Market",
        "source": "plan",
    }
    south = gaps.resolve(source, {"name": "South Bank", "source": "plan"})
    assert south is not None and (south["qid"], south["category"]) == ("Q900203", "neighborhood")
    assert gaps.resolve(source, {"name": "Sky Garden", "source": "plan"}) is None


def test_cinemas_and_pubs_are_not_requested_as_sights():
    source = SearchSource(
        {
            "Vue Piccadilly": [hit("Q900206", "Vue Piccadilly")],
            "The Lamb": [hit("Q900207", "The Lamb", description="pub in Bloomsbury")],
        },
        {"Q900206": place("Q900206"), "Q900207": place("Q900207")},
    )
    assert gaps.resolve(source, {"name": "Vue Piccadilly", "source": "guide"}) is None
    assert gaps.resolve(source, {"name": "The Lamb", "source": "guide"}) is None
    assert source.calls == ["The Lamb"]  # the cinema name is skipped without a lookup


def test_a_guide_listing_must_lie_near_the_place_and_keeps_its_category():
    source = SearchSource(
        {"The Stables Market": [hit("Q900205", "Stables Market", "The Stables Market")]},
        {"Q900205": place("Q900205", latitude=51.5, longitude=-0.12)},
    )
    near = {
        "name": "The Stables Market",
        "source": "guide",
        "category": "market",
        "near": (51.501, -0.12),
    }
    assert gaps.resolve(source, near)["category"] == "market"
    far = {**near, "near": (51.53, -0.12)}  # over 3 km from the listing
    assert gaps.resolve(source, far) is None


def test_categories_come_from_types_then_descriptions():
    assert gaps.category_of(place("Q1", types=("Q79007",)), "") == "street"
    assert gaps.category_of(place("Q1", types=("Q33506",)), "") == "museum"
    assert gaps.category_of(place("Q1", types=("Q5",)), "a covered market hall") == "market"
    assert gaps.category_of(place("Q1", types=("Q5",)), "something else") == "tourist_attraction"


def test_requested_names_come_from_plans_and_unlinked_guide_listings(db):
    import uuid

    from sqlalchemy import text

    from app.knowledge import GuideListing

    principal, conversation = actor(db)
    with db.begin() as session:
        session.add(
            GuideListing(
                page="London/Camden",
                revision="1",
                name="The Stables Market",
                kind="buy",
                category="market",
                latitude=51.54,
                longitude=-0.15,
                qid=None,
                licence="CC-BY-SA-4.0",
                retrieved_at=datetime.now(UTC),
            )
        )
        session.add(
            GuideListing(
                page="London/Camden",
                revision="1",
                name="A Boot Shop",
                kind="buy",
                category="street",
                latitude=51.54,
                longitude=-0.15,
                qid=None,
                licence="CC-BY-SA-4.0",
                retrieved_at=datetime.now(UTC),
            )
        )
        run = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO agent_runs (id, conversation_id, principal_id, network_key, "
                "request_key, request_hash, request, mode, status, cancel_requested, result, "
                "deadline) VALUES (:r, :c, :p, 'n', 'k', 'h', '{}', 'live', 'completed', "
                "false, '{}', now())"
            ),
            {"r": run, "c": conversation, "p": principal},
        )
        session.execute(
            text(
                "INSERT INTO tool_executions (id, run_id, logical_key, tool, request_hash, "
                "result) VALUES (:i, :r, 'tool:1', 'select_trip', 'h', CAST(:res AS jsonb))"
            ),
            {
                "i": uuid.uuid4(),
                "r": run,
                "res": '{"data": {"unverified": ["Camden Market", "camden market!"]}}',
            },
        )
    names = gaps.requested_names(db)
    assert [n["name"] for n in names] == ["Camden Market", "The Stables Market"]
    assert names[1]["category"] == "market" and names[1]["near"] == (51.54, -0.15)
