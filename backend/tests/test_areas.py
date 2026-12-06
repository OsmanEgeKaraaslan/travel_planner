"""London areas from Wikidata: reading, radius and storage (synthetic fixtures; offline)."""

import pytest
from sqlalchemy import select

from app.ingestion import areas
from app.ingestion.sources import QUERY_API, WD_API
from app.knowledge import Area


class Config:
    maxlag = 5


class AreaSource:
    """SPARQL and entity reads from fixtures; no network."""

    config = Config()

    def __init__(self, bindings, entities):
        self.bindings, self.records, self.calls = bindings, entities, []

    def get(self, endpoint, params):
        self.calls.append(endpoint)
        if endpoint == QUERY_API:
            return {"results": {"bindings": self.bindings}}
        assert endpoint == WD_API and params["action"] == "wbgetentities"
        ids = params["ids"].split("|")
        assert len(ids) <= areas.BATCH
        return {"entities": {i: self.records[i] for i in ids if i in self.records}}


def binding(qid, kind):
    return {
        "item": {"value": f"http://www.wikidata.org/entity/{qid}"},
        "kind": {"value": kind},
    }


def place(name, latitude=51.5, longitude=-0.1, aliases=(), area=None):
    claims = {
        "P625": [
            {
                "rank": "normal",
                "mainsnak": {
                    "datavalue": {"value": {"latitude": latitude, "longitude": longitude}}
                },
            }
        ]
    }
    if area:
        amount, unit = area
        claims["P2046"] = [
            {
                "rank": "normal",
                "mainsnak": {
                    "datavalue": {
                        "value": {
                            "amount": f"+{amount}",
                            "unit": f"http://www.wikidata.org/entity/{unit}",
                        }
                    }
                },
            }
        ]
    return {
        "labels": {"en": {"value": name}} if name else {},
        "aliases": {"en": [{"value": a} for a in aliases]},
        "claims": claims,
    }


def test_areas_are_read_with_a_radius_and_kept_inside_london():
    source = AreaSource(
        [
            binding("Q900301", "area"),
            binding("Q900302", "borough"),
            binding("Q900302", "area"),  # a borough also typed as an area stays a borough
            binding("Q900303", "area"),
            binding("Q900304", "area"),
            binding("not-a-qid", "area"),
        ],
        {
            "Q900301": place("Synthetic Town", aliases=["Synthetic"], area=(3.14159, "Q712226")),
            "Q900302": place("London Borough of Synthetic"),
            "Q900303": place("Far Town", latitude=54.0),
            "Q900304": place(""),
            areas.CITY_OF_LONDON: place("City of London", area=(290, "Q35852")),
        },
    )
    rows = {r["name"]: r for r in areas.fetch(source)}
    assert set(rows) == {"Synthetic Town", "London Borough of Synthetic", "City of London"}
    assert rows["Synthetic Town"]["radius_m"] == 1000  # pi km2
    assert rows["Synthetic Town"]["aliases"] == ["Synthetic"]
    assert rows["London Borough of Synthetic"]["kind"] == "borough"
    assert rows["London Borough of Synthetic"]["radius_m"] == areas.DEFAULT_RADIUS_M["borough"]
    assert rows["City of London"]["kind"] == "city"
    assert rows["City of London"]["radius_m"] == pytest.approx(961, abs=1)  # 290 ha


def test_radius_is_bounded_and_unknown_units_fall_back():
    tiny = place("Tiny", area=(0.01, "Q712226"))
    huge = place("Huge", area=(400, "Q712226"))
    odd = place("Odd", area=(5, "Q999999"))
    assert areas.radius(tiny, "area") == areas.MIN_RADIUS_M
    assert areas.radius(huge, "borough") == areas.MAX_RADIUS_M
    assert areas.radius(odd, "area") == areas.DEFAULT_RADIUS_M["area"]


@pytest.mark.integration
def test_a_fresh_read_replaces_the_stored_areas(db):
    first = {
        "qid": "Q900301",
        "name": "Synthetic Town",
        "aliases": ["Synthetic"],
        "kind": "area",
        "latitude": 51.5,
        "longitude": -0.1,
        "radius_m": 1200,
    }
    assert areas.store(db, [first]) == {"areas": 1, "boroughs": 0, "with_aliases": 1}
    second = {**first, "qid": "Q900302", "name": "Other Town", "aliases": []}
    areas.store(db, [second])
    with db() as session:
        stored = session.scalars(select(Area)).all()
    assert [a.name for a in stored] == ["Other Town"]
    assert stored[0].licence == "CC0-1.0"
