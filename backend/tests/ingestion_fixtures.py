"""Original synthetic fixtures. These are never production POIs or live provider responses."""

from copy import deepcopy

from app.ingestion.contracts import MODEL_REVISION, IngestionConfig
from app.ingestion.sources import Wikimedia


def entity(qid="Q900001", name="Synthetic Museum", title="Synthetic Museum"):
    def claim(value):
        return {"rank": "normal", "mainsnak": {"datavalue": {"value": value}}}

    return {
        "id": qid,
        "lastrevid": 1,
        "modified": "2026-01-01T00:00:00Z",
        "labels": {"en": {"value": name}},
        "aliases": {"en": [{"value": "Fixture alias"}]},
        "descriptions": {"en": {"value": "synthetic cultural fixture, not a real attraction"}},
        "sitelinks": {"enwiki": {"title": title}},
        "claims": {
            "P625": [
                claim(
                    {
                        "latitude": 51.5,
                        "longitude": -0.12,
                        "globe": "http://www.wikidata.org/entity/Q2",
                    }
                )
            ],
            "P31": [claim({"id": "Q33506"})],
            "P149": [claim({"id": "Q900100"})],
            "P571": [claim({"time": "+1800-00-00T00:00:00Z", "precision": 9})],
            "P17": [claim({"id": "Q145"})],
            "P856": [claim("https://example.invalid/synthetic-museum")],
            "P18": [claim("Synthetic fixture photo.jpg")],
            # Volatile facts are intentionally not selected into knowledge templates.
            "P3025": [claim("opening hours: 24/7")],
        },
    }


def page(title="Synthetic Museum", pageid=900001):
    return {
        "title": title,
        "pageid": pageid,
        "lastrevid": 10,
        "revisions": [{"revid": 10, "timestamp": "2026-01-01T00:00:00Z"}],
        "extract": (
            "The Synthetic Museum is an original test fixture. "
            "It was founded in 1800 and has a documented fictional Gothic design. "
            "The fictional collection exhibits imaginary historical objects "
            "and original test drawings. "
            "Its imaginary galleries contain a synthetic military-history display, "
            "a fictional archive and an invented architecture exhibit used only for testing. "
            "This content is synthetic and must never be loaded as production data."
        ),
    }


class FixtureSource(Wikimedia):
    def __init__(self, config: IngestionConfig):
        self.config = config
        self.labels = {"Q900100": "Synthetic Gothic", "Q33506": "museum"}
        self.requests, self.bytes, self.retries = 0, 0, 0
        self.records = {
            "Q84": entity("Q84", "Synthetic city", "Synthetic city"),
            "Q900001": entity(),
        }
        self.pages = {"Synthetic city": page("Synthetic city", 900002), "Synthetic Museum": page()}
        self.fail_discovery = False

    def wikipedia_rights(self):
        pass

    def discover_destinations(self):
        return ["Q84"]

    def discover_places(self, category, after=""):
        if self.fail_discovery:
            raise RuntimeError("Synthetic interruption")
        return (["Q900001"] if category == "museum" else []), False

    def entities(self, ids, *, labels_only=False):
        self.requests += 1
        result = {}
        for qid in ids:
            if qid == "Q145":
                result[qid] = {
                    "id": qid,
                    "claims": {"P297": [{"mainsnak": {"datavalue": {"value": "GB"}}}]},
                }
            else:
                result[qid] = deepcopy(self.records.get(qid, {"id": qid, "missing": ""}))
        return result

    def resolve_labels(self, entities):
        pass

    def commons_images(self, files):
        return {
            name: {
                "file": name,
                "thumb_url": "https://upload.wikimedia.org/synthetic/640px-fixture.jpg",
                "page_url": "https://commons.wikimedia.org/wiki/File:Synthetic_fixture_photo.jpg",
                "author": "Synthetic Author",
                "licence": "CC BY-SA 4.0",
                "licence_url": "https://creativecommons.org/licenses/by-sa/4.0",
            }
            for name in files
            if name == "Synthetic fixture photo.jpg"
        }

    def wikipedia_pages(self, titles):
        return {title: deepcopy(self.pages[title]) for title in titles if title in self.pages}


class FixtureEncoder:
    """Explicit fake embeddings for routine tests only. Live smoke uses LocalBGE."""

    name = "bge-small-en-v1.5-cls-v1"
    revision = MODEL_REVISION

    def __init__(self):
        self.calls = 0
        self.fail = False

    def encode(self, texts):
        self.calls += len(texts)
        if self.fail:
            raise RuntimeError("Synthetic embedding failure")
        return [[1.0] + [0.0] * 383 for _ in texts]
