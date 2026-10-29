"""Real PostgreSQL checks of context linkage and independent result auditing."""

import pytest
from sqlalchemy import select
from test_search import catalogue as _catalogue

from app.ingestion.chunking import CHUNK_TOKENS
from app.knowledge import DocumentEvidence, SemanticDocument, SourceAssertion, SourceRecord
from app.retrieval_audit import audit_results
from app.search_contracts import PlaceSearch
from app.search_evaluation import corpus_fingerprint

catalogue = _catalogue
pytestmark = pytest.mark.integration


def test_published_chunks_link_only_rendered_assertions(db, catalogue):
    with db() as session:
        docs = list(session.scalars(select(SemanticDocument).where(SemanticDocument.published)))
        assert len(docs) > 3
        for doc in docs:
            assertions = list(
                session.scalars(
                    select(SourceAssertion)
                    .join(DocumentEvidence, DocumentEvidence.assertion_id == SourceAssertion.id)
                    .where(DocumentEvidence.document_id == doc.id)
                )
            )
            keys = {a.key for a in assertions}
            assert "name" in keys
            assert not keys.intersection(
                {"coordinates", "official_websites", "category", "countries"}
            )
            assert {(str(a.source_id), a.revision) for a in assertions} == {
                (m["source_id"], m["revision"]) for m in doc.manifest
            }
            parent = next(a.value for a in assertions if a.key == "name")
            assert doc.text.startswith(parent + "\n")
            assert len(doc.text.encode()) <= CHUNK_TOKENS


@pytest.mark.parametrize("strategy", ["lexical_only", "vector_only", "hybrid"])
@pytest.mark.parametrize("corruption", ["foreign_owner", "wrong_revision"])
def test_foreign_or_uncited_revision_assertions_exclude_chunk(db, catalogue, strategy, corruption):
    request = PlaceSearch(query="synthetic")
    with db.begin() as session:
        doc = session.scalar(select(SemanticDocument).where(SemanticDocument.place_id.is_not(None)))
        target_id = doc.id
        if corruption == "foreign_owner":
            source = session.scalar(
                select(SourceRecord).where(SourceRecord.destination_id.is_not(None))
            )
            assertion = session.scalar(
                select(SourceAssertion).where(SourceAssertion.source_id == source.id)
            )
        else:
            source = session.scalar(
                select(SourceRecord).where(SourceRecord.place_id == doc.place_id)
            )
            original = session.scalar(
                select(SourceAssertion).where(SourceAssertion.source_id == source.id)
            )
            assertion = SourceAssertion(
                source_id=source.id,
                revision="uncited-revision",
                key="name",
                value=original.value,
                pointer=original.pointer,
                observed_at=original.observed_at,
            )
            session.add(assertion)
            session.flush()
        session.add(DocumentEvidence(document_id=doc.id, assertion_id=assertion.id))
    result = catalogue.search(request, strategy)
    assert all(item.document_id != target_id for hit in result.results for item in hit.evidence)


def test_independent_audit_catches_bad_filters_and_evidence(db, catalogue):
    request = PlaceSearch(query="synthetic", categories=["museum"])
    result = catalogue.search(request)
    assert result.results
    assert audit_results(request, result, db) == (0, 0)
    changed = result.model_copy(deep=True)
    changed.results[0].category = "church"
    changed.results[0].evidence[0].text = "Unsupported replacement text"
    filters, evidence = audit_results(request, changed, db)
    assert filters == 1 and evidence == 1


def test_corpus_fingerprint_invalidates_on_permissions_and_stays_read_only(db, catalogue):
    engine = db.kw["bind"]
    before = corpus_fingerprint(engine)
    assert before == corpus_fingerprint(engine)
    with db.begin() as session:
        source = session.scalar(select(SourceRecord))
        source.permissions = {**source.permissions, "embed": False}
    assert before != corpus_fingerprint(engine)
