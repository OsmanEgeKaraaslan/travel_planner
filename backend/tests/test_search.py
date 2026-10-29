"""Synthetic retrieval tests; live-model relevance is measured separately."""

import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from ingestion_fixtures import FixtureEncoder, FixtureSource, entity, page
from pydantic import ValidationError
from sqlalchemy import select, text

from app.config import Settings
from app.ingestion.contracts import MODEL_REVISION, IngestionConfig
from app.ingestion.normalize import normalize
from app.ingestion.pipeline import Pipeline
from app.knowledge import (
    DocumentEmbedding,
    DocumentEvidence,
    EmbeddingProfile,
    SemanticDocument,
    SourceRecord,
)
from app.main import create_app
from app.models import Destination, Place
from app.search import PROFILE, QueryEncoder, SearchService
from app.search_contracts import Bounds, DestinationSearch, PlaceSearch, Radius

pytestmark = pytest.mark.integration


class FakeQueries:
    name, revision = PROFILE, MODEL_REVISION

    def encode_query(self, query):
        return [1.0] + [0.0] * 383

    def token_count(self, value):
        return len(value.encode())  # Conservative bound; not a real tokenizer.


@pytest.fixture
def catalogue(db):
    config = IngestionConfig(user_agent="SyntheticSearchTests/1.0 (offline fixtures)")
    pipeline = Pipeline(db, config, FixtureSource(config), FixtureEncoder())
    pipeline.execute()
    other = normalize(
        entity("Q900002", "Synthetic Chapel"), "place", "church", {}, page(pageid=900003)
    )
    other.latitude += 0.05
    other.sources[0].claims["coordinates"]["latitude"] = other.latitude
    pipeline.publish(other)
    return SearchService(db, FakeQueries())


@pytest.mark.parametrize("strategy", ["lexical_only", "hybrid", "vector_only"])
def test_filters_apply_to_both_branches_and_keep_citations(db, catalogue, strategy):
    with db() as session:
        destination = session.scalar(select(Destination.id))
        church = session.scalar(select(Place.id).where(Place.primary_category == "church"))
    request = PlaceSearch(
        query="synthetic",
        destination_id=destination,
        categories=["museum"],
        country_codes=["gb"],
        tag_ids=["Q900100"],
    )
    result = catalogue.search(request, strategy)
    assert len(result.results) == 1
    hit = result.results[0]
    assert hit.category == "museum" and hit.country_code == "GB"
    assert hit.coverage == "cultural_knowledge_only"
    assert hit.evidence[0].citations[0].revision
    # A chunk now cites only the assertions it actually renders. An unrelated
    # Wikipedia article must not be attached to a Wikidata-only overview.
    excerpt = catalogue.search(
        PlaceSearch(query="fictional collection", categories=["museum"]), "lexical_only"
    )
    assert any(
        c.attribution.get("history_url")
        for h in excerpt.results
        for item in h.evidence
        for c in item.citations
    )
    assert not catalogue.search(
        request.model_copy(update={"exclude_ids": [hit.id]}), strategy
    ).results
    assert not catalogue.search(
        request.model_copy(update={"destination_id": uuid.uuid4()}), strategy
    ).results
    assert not catalogue.search(
        request.model_copy(update={"tag_ids": ["Q12345"]}), strategy
    ).results
    assert not catalogue.search(
        request.model_copy(update={"country_codes": ["FR"]}), strategy
    ).results
    assert not catalogue.search(
        request.model_copy(update={"exclude_categories": ["museum"]}), strategy
    ).results
    assert church != hit.id


@pytest.mark.parametrize("strategy", ["lexical_only", "hybrid", "vector_only"])
def test_geo_radius_box_and_no_silent_broadening(catalogue, strategy):
    result = catalogue.search(
        PlaceSearch(query="synthetic", radius=Radius(latitude=51.5, longitude=-0.12, km=1)),
        strategy,
    )
    assert len(result.results) == 1 and result.results[0].distance_km < 0.001
    box = Bounds(west=-0.13, east=-0.11, south=51.49, north=51.51)
    assert len(catalogue.search(PlaceSearch(query="synthetic", bounds=box), strategy).results) == 1
    assert not catalogue.search(
        PlaceSearch(query="synthetic", radius=Radius(latitude=0, longitude=0, km=1)), strategy
    ).results
    assert not catalogue.search(
        PlaceSearch(query="synthetic", bounds=Bounds(west=170, east=-170, south=-90, north=90)),
        strategy,
    ).results


def test_alias_is_searchable_without_semantic_encoder(catalogue):
    catalogue.encoder = None
    result = catalogue.search(PlaceSearch(query="  Fixture   alias  "))
    assert result.mode == "lexical_only"
    assert result.results and result.evidence_tokens <= 6000


@pytest.mark.parametrize("query", ["the and of", "-museum", "!!!"])
def test_queries_without_positive_terms_abstain(catalogue, query):
    result = catalogue.search(PlaceSearch(query=query))
    assert not result.results and result.mode == "lexical_only"


def test_owner_types_and_coverage_do_not_mix(db, catalogue):
    result = catalogue.search(DestinationSearch(query="synthetic", country_codes=["GB"]))
    assert result.kind == "destination" and len(result.results) == 1
    assert result.results[0].category is None
    assert result.results[0].coverage == "planning_supported"
    assert catalogue.search(
        DestinationSearch(query="synthetic", coverage="planning_supported")
    ).results
    with db.begin() as session:
        destination = session.scalar(select(Destination))
        destination.longitude = 179.9
    across = catalogue.search(
        DestinationSearch(query="synthetic", radius=Radius(latitude=51.5, longitude=-179.9, km=20))
    )
    assert len(across.results) == 1  # Antimeridian-aware bounding and exact distance.


@pytest.mark.parametrize(
    "failure", ["revision", "prefix", "model", "hash", "nonfinite", "exception"]
)
def test_model_isolation_stale_hash_and_explicit_fallback(db, catalogue, failure):
    with db.begin() as session:
        profile = session.scalar(select(EmbeddingProfile))
        if failure == "revision":
            profile.revision = "wrong"
        if failure == "model":
            profile.model = "wrong/model"
        if failure == "prefix":
            profile.configuration = {**profile.configuration, "query_prefix": "wrong"}
        if failure == "hash":
            for embedding in session.scalars(select(DocumentEmbedding)):
                embedding.content_hash = "0" * 64
    if failure == "nonfinite":
        catalogue.encoder.encode_query = lambda _: [float("nan")] * 384
    if failure == "exception":

        def broken(_):
            raise RuntimeError("synthetic encoder failure")

        catalogue.encoder.encode_query = broken
    result = catalogue.search(PlaceSearch(query="synthetic"), "vector_only")
    if failure == "hash":
        assert result.mode == "vector_only" and not result.results
    else:
        assert result.mode == "lexical_only" and result.results and result.profile is None


@pytest.mark.parametrize(
    "failure",
    ["quarantined", "retired", "restricted", "licence", "permissions", "evidence", "unpublished"],
)
def test_ineligible_evidence_never_reaches_either_branch(db, catalogue, failure):
    with db.begin() as session:
        if failure in {"quarantined", "retired"}:
            for owner in session.scalars(select(Place)):
                owner.status = failure
        elif failure == "evidence":
            session.execute(text("DELETE FROM document_evidence"))
        elif failure == "unpublished":
            for doc in session.scalars(select(SemanticDocument)):
                doc.published = False
        else:
            for src in session.scalars(select(SourceRecord)):
                if failure == "restricted":
                    src.status = "restricted"
                if failure == "licence":
                    src.licence = "unreviewed"
                if failure == "permissions":
                    src.permissions = {}
    assert not catalogue.search(PlaceSearch(query="synthetic")).results


def test_chunk_collapse_is_before_branch_limit(db, catalogue):
    with db.begin() as session:
        original = session.scalar(
            select(SemanticDocument).where(SemanticDocument.place_id.is_not(None))
        )
        embedding = session.scalar(
            select(DocumentEmbedding).where(DocumentEmbedding.document_id == original.id)
        )
        assertion = session.scalar(
            select(DocumentEvidence.assertion_id).where(DocumentEvidence.document_id == original.id)
        )
        for _ in range(60):
            doc = SemanticDocument(
                place_id=original.place_id,
                text=original.text,
                content_hash=original.content_hash,
                template_version=original.template_version,
                manifest=original.manifest,
                published=True,
            )
            session.add(doc)
            session.flush()
            session.add(
                DocumentEmbedding(
                    document_id=doc.id,
                    profile_id=embedding.profile_id,
                    content_hash=doc.content_hash,
                    vector=embedding.vector,
                )
            )
            session.add(DocumentEvidence(document_id=doc.id, assertion_id=assertion))
    result = catalogue.search(PlaceSearch(query="synthetic"))
    assert len(result.results) == 2
    assert len({hit.id for hit in result.results}) == 2
    assert all(len(hit.evidence) <= 2 for hit in result.results)
    assert result.evidence_tokens <= 6000


def test_query_instruction_and_no_document_prefix_mutation():
    from unittest.mock import Mock

    encoder = object.__new__(QueryEncoder)
    import threading

    encoder.lock = threading.Lock()
    encoder.model = Mock()
    encoder.model.encode.return_value = [[1.0] + [0.0] * 383]
    encoder.encode_query("gardens")
    encoder.model.encode.assert_called_once_with(
        ["Represent this sentence for searching relevant passages: gardens"]
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"query": "   "},
        {"query": "x" * 241},
        {"query": "x", "limit": 21},
        {"query": "x", "language": "fr"},
        {"query": "x", "tag_ids": ["not-sql"]},
        {"query": "x", "country_codes": ["GB;DROP"]},
        {"query": "x", "categories": ["unknown"]},
        {"query": "x", "radius": {"latitude": float("inf"), "longitude": 0, "km": 1}},
        {"query": "x", "bounds": {"west": 0, "east": 1, "south": 2, "north": 1}},
    ],
)
def test_bounded_typed_input(payload):
    with pytest.raises(ValidationError):
        PlaceSearch(**payload)


def test_search_api_openapi_errors_and_admission(db, catalogue):
    app = create_app(
        Settings(
            database_url=db.kw["bind"].url.render_as_string(hide_password=False),
            session_secret="synthetic-test-secret-" * 3,
            allowed_origin="https://travel.test",
            _env_file=None,
        )
    )
    app.state.search = catalogue
    app.state.search_admission.per_minute = 2
    with TestClient(app, base_url="https://travel.test") as client:
        headers = {"origin": "https://travel.test"}
        assert "/api/v1/search/places" in client.get("/openapi.json").json()["paths"]
        assert (
            client.post(
                "/api/v1/search/places", json={"query": "synthetic"}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/search/destinations", json={"query": "synthetic"}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/search/places", json={"query": "synthetic"}, headers=headers
            ).status_code
            == 429
        )
        assert client.post("/api/v1/search/places", json={"query": "synthetic"}).status_code == 403
        assert (
            client.post(
                "/api/v1/search/places",
                json={"query": "x", "sql": "DROP TABLE places"},
                headers=headers,
            ).status_code
            == 422
        )
        assert client.get("/api/v1/capabilities").json()["live_ai"] is False


def test_parameterized_hostile_query_preserves_schema(db, catalogue):
    assert not catalogue.search(
        PlaceSearch(query="'; DROP TABLE places; --"), "lexical_only"
    ).results
    with db() as session:
        assert session.scalar(select(Place))


def test_null_control_character_is_rejected_before_database():
    with pytest.raises(ValidationError):
        PlaceSearch(query="bad\x00query")


def test_projection_migration_roundtrip_preserves_published_evidence(db, catalogue):
    migration = Config("alembic.ini")
    with db() as session:
        before = session.scalar(text("SELECT count(*) FROM semantic_documents"))
    try:
        command.downgrade(migration, "0002_ingestion")
        with db() as session:
            assert session.scalar(text("SELECT count(*) FROM semantic_documents")) == before
    finally:
        command.upgrade(migration, "head")
    with db() as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM semantic_documents WHERE search_vector @@ "
                    "plainto_tsquery('english','synthetic')"
                )
            )
            == before
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM pg_indexes WHERE indexname='ix_document_search' "
                    "AND indexdef LIKE '%USING gin%'"
                )
            )
            == 1
        )
    command.check(migration)


def test_api_concurrency_limit_rejects_without_waiting(db, catalogue):
    app = create_app(
        Settings(
            database_url=db.kw["bind"].url.render_as_string(hide_password=False),
            session_secret="synthetic-test-secret-" * 3,
            allowed_origin="https://travel.test",
            _env_file=None,
        )
    )
    app.state.search = catalogue
    with TestClient(app, base_url="https://travel.test") as client:
        admission = app.state.search_admission
        assert admission.slots.acquire(blocking=False)
        assert admission.slots.acquire(blocking=False)
        try:
            response = client.post(
                "/api/v1/search/places",
                json={"query": "synthetic"},
                headers={"origin": "https://travel.test"},
            )
            assert response.status_code == 429 and response.json()["code"] == "SEARCH_LIMIT"
        finally:
            admission.slots.release()
            admission.slots.release()
