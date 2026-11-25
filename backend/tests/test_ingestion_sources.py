import json
from pathlib import Path

import httpx
import pytest
from ingestion_fixtures import entity, page

from app.ingestion.contracts import Deferred, IngestionConfig, SourceFailure
from app.ingestion.normalize import document_text, format_source_date, normalize
from app.ingestion.pipeline import chunks
from app.ingestion.sources import CCBYSA, WD_API, Wikimedia, safe_official_url


def reader(handler, **settings):
    return Wikimedia(
        IngestionConfig(user_agent="SyntheticIngestionTests/1.0 (offline fixtures)", **settings),
        httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda _: None,
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        ({"time": "+1101-01-17T00:00:00Z", "precision": 7}, "12th century"),
        ({"time": "+2010-01-01T00:00:00Z", "precision": 8}, "2010s"),
        ({"time": "+1673-01-01T00:00:00Z", "precision": 9}, "1673"),
        ({"time": "-0044-00-00T00:00:00Z", "precision": 9}, "44 BCE"),
        ({"time": "+1825-02-03T00:00:00Z", "precision": 10}, "1825-02"),
        ({"time": "+1825-02-03T00:00:00Z", "precision": 11}, "1825-02-03"),
    ],
)
def test_source_dates_preserve_precision(value, expected):
    assert format_source_date(value) == expected


def test_retry_after_defers_without_retry_storm():
    source = reader(lambda request: httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(Deferred):
        source.get(WD_API, {})
    assert source.requests == 1


def test_maxlag_and_transient_read_retry():
    responses = [
        httpx.Response(200, json={"error": {"code": "maxlag"}}),
        httpx.Response(200, json={"entities": {}}),
    ]
    source = reader(lambda request: responses.pop(0))
    assert source.get(WD_API, {}) == {"entities": {}}
    assert source.retries == 1


def test_unknown_endpoint_and_oversize():
    source = reader(lambda request: httpx.Response(200, content=b"x" * 1001), max_bytes=1000)
    with pytest.raises(SourceFailure):
        source.get("https://127.0.0.1/", {})
    assert source.requests == 0
    with pytest.raises(Deferred):
        source.get(WD_API, {})


@pytest.mark.parametrize("url", [CCBYSA, CCBYSA + "deed.en"])
def test_rights_recognized(url):
    source = reader(
        lambda request: httpx.Response(200, json={"query": {"rightsinfo": {"url": url}}})
    )
    source.wikipedia_rights()


def test_unreviewed_rights_fail_closed():
    source = reader(
        lambda request: httpx.Response(
            200, json={"query": {"rightsinfo": {"url": "https://example.invalid/rights"}}}
        )
    )
    with pytest.raises(SourceFailure):
        source.wikipedia_rights()


def test_redirect_and_rename_pages_resolve_stable_identity():
    payload = {
        "query": {
            "normalized": [{"from": "old_name", "to": "Old name"}],
            "redirects": [{"from": "Old name", "to": "New name"}],
            "pages": {"900001": page("New name")},
        }
    }
    source = reader(lambda request: httpx.Response(200, json=payload))
    resolved = source.wikipedia_pages(["old_name"])
    candidate = normalize(entity(title="old_name"), "place", "museum", {}, resolved["old_name"])
    assert candidate.sources[1].external_id == "en:900001"
    assert candidate.sources[1].attribution["title"] == "New name"
    assert "oldid=10" in candidate.sources[1].url


def test_no_volatile_embedding_claims_and_missing_coordinates():
    candidate = normalize(entity(), "place", "museum", {"Q900100": "Synthetic Gothic"}, page())
    assert "opening hours" not in document_text(candidate)
    assert "Gothic" in document_text(candidate)
    assert all(s.permissions["embed"] for s in candidate.sources)
    invalid = entity()
    invalid["claims"].pop("P625")
    with pytest.raises(ValueError, match="coordinates"):
        normalize(invalid, "place", "museum", {}, None)


def test_outdated_extract_revision_not_attributed_to_new_revision():
    stale = page()
    stale["lastrevid"] = 11
    result = normalize(entity(), "place", "museum", {}, stale)
    assert len(result.sources) == 1


def test_safe_url_is_not_a_fetch_permission():
    assert safe_official_url("javascript:alert(1)") is None
    assert safe_official_url("https://user:pass@example.invalid") is None
    assert safe_official_url("https://example.invalid/tickets") is not None


def test_discovery_is_distinct_bounded_and_fixed_scope():
    def handler(request):
        query = request.url.params["query"]
        assert "SELECT DISTINCT" in query
        assert "LIMIT 150" in query
        assert "P1435" in query
        assert "wikibase:sitelinks" in query  # popularity read alongside each page
        return httpx.Response(200, json={"results": {"bindings": []}})

    source = reader(handler)
    assert source.discover_places("historic_building") == ([], False)
    with pytest.raises(ValueError):
        source.discover_places("arbitrary")


def test_chunking_preserves_words_and_caps_size():
    original = " ".join(["synthetic"] * 500)
    result = chunks(original)
    assert " ".join(result) == original
    assert max(len(part.split()) for part in result) <= 100


def test_recorded_cc0_scope_entity_contract():
    fixture = json.loads(
        (Path(__file__).parent / "fixtures/wikidata-london.json").read_text(encoding="utf-8")
    )
    assert fixture["licence"] == "CC0-1.0"
    candidate = normalize(fixture["entity"], "destination", "city", {}, None)
    assert candidate.qid == "Q84"
    assert candidate.timezone == "Europe/London"
    assert candidate.sources[0].revision


def test_policy_rejection_is_not_retried():
    source = reader(lambda request: httpx.Response(403))
    with pytest.raises(SourceFailure, match="robot policy"):
        source.get(WD_API, {})
    assert source.requests == 1


def test_maxlag_response_honors_long_retry_after_header():
    source = reader(
        lambda request: httpx.Response(
            200,
            json={"error": {"code": "maxlag"}},
            headers={"Retry-After": "120"},
        )
    )
    with pytest.raises(Deferred):
        source.get(WD_API, {})
    assert source.requests == 1


def test_configured_read_lag_is_sent_to_source():
    def handler(request):
        assert request.url.params["maxlag"] == "10"
        return httpx.Response(200, json={"entities": {}})

    source = reader(handler, maxlag=10)
    assert source.entities(["Q84"]) == {}
    with pytest.raises(ValueError):
        IngestionConfig(user_agent="SyntheticIngestionTests/1.0 (offline fixtures)", maxlag=11)


def test_real_client_requires_contact_before_network():
    config = IngestionConfig(user_agent="SyntheticIngestionTests/1.0 (no contact)")
    with pytest.raises(ValueError, match="operator contact"):
        Wikimedia(config)


def test_country_continent_does_not_establish_city_continent():
    outside = entity("Q900010", "Synthetic city outside Europe")
    with pytest.raises(ValueError, match="European-continent"):
        normalize(outside, "destination", "city", {}, None)


def test_commons_attribution_requires_creator_licence_and_wikimedia_hosts():
    from app.ingestion.sources import commons_attribution

    info = {
        "thumburl": "https://upload.wikimedia.org/a/640px-x.jpg",
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:X.jpg",
    }
    meta = {
        "Artist": {"value": '<a href="https://example.invalid">Jane <b>Doe</b></a>'},
        "LicenseShortName": {"value": "CC BY-SA 4.0"},
        "LicenseUrl": {"value": "http://creativecommons.org/licenses/by-sa/4.0"},
    }
    image = commons_attribution("X.jpg", info, meta)
    assert image["author"] == "Jane Doe"  # HTML stripped, text kept
    assert image["licence_url"].startswith("https://")
    assert commons_attribution("X.jpg", info, {**meta, "Artist": {"value": ""}}) is None
    assert commons_attribution("X.jpg", info, {**meta, "LicenseShortName": {}}) is None
    thumb_host = {**info, "thumburl": "https://thumb.wikimedia.org/wikipedia/commons/t.jpg"}
    assert commons_attribution("X.jpg", thumb_host, meta) is not None
    elsewhere = {**info, "thumburl": "https://example.invalid/x.jpg"}
    assert commons_attribution("X.jpg", elsewhere, meta) is None
    public = {"LicenseShortName": {"value": "Public domain"}}
    assert commons_attribution("X.jpg", info, public)["author"].startswith("Unknown author")


def test_commons_metadata_maps_normalized_titles():
    def handler(request):
        assert request.url.host == "commons.wikimedia.org"
        assert request.url.params["titles"] == "File:Some_photo.jpg"
        return httpx.Response(
            200,
            json={
                "query": {
                    "normalized": [{"from": "File:Some_photo.jpg", "to": "File:Some photo.jpg"}],
                    "pages": {
                        "1": {
                            "title": "File:Some photo.jpg",
                            "imageinfo": [
                                {
                                    "thumburl": "https://upload.wikimedia.org/t.jpg",
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:S",
                                    "extmetadata": {
                                        "Artist": {"value": "A. Person"},
                                        "LicenseShortName": {"value": "CC BY 4.0"},
                                        "LicenseUrl": {
                                            "value": "https://creativecommons.org/licenses/by/4.0"
                                        },
                                    },
                                }
                            ],
                        }
                    },
                }
            },
        )

    images = reader(handler).commons_images(["Some_photo.jpg", "bad|name.jpg"])
    assert list(images) == ["Some_photo.jpg"] and images["Some_photo.jpg"]["author"] == "A. Person"


def test_discovery_ranks_pages_by_sitelinks_and_keeps_pages_after_a_failure():
    calls = []

    def row(qid, links):
        return {
            "item": {"value": f"http://www.wikidata.org/entity/{qid}"},
            "ordinal": {"value": qid[1:]},
            "links": {"value": str(links)},
        }

    def handler(request):
        calls.append(request.url.params["query"])
        if len(calls) == 1:
            rows = [row(f"Q{100 + i}", i % 7) for i in range(150)]
            rows[10] = row("Q110", 90)  # a well-known place in the middle of the page
            return httpx.Response(200, json={"results": {"bindings": rows}})
        return httpx.Response(502, text="Bad gateway")

    source = reader(handler)
    ids, truncated = source.discover_places("museum")
    assert ids[0] == "Q110" and len(ids) == source.config.per_category
    assert truncated is True
    assert "FILTER(?ordinal > 249)" in calls[1]
