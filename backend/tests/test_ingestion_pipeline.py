import uuid

import pytest
from ingestion_fixtures import FixtureEncoder, FixtureSource, entity, page
from sqlalchemy import func, select, text

from app.ingestion.contracts import IngestionConfig, SourceFailure
from app.ingestion.normalize import normalize
from app.ingestion.pipeline import Pipeline, rebuild_publications, revalidate_publications
from app.knowledge import (
    DocumentEmbedding,
    DocumentEvidence,
    IngestionIssue,
    IngestionRun,
    SemanticDocument,
    SourceAssertion,
    SourceRecord,
)
from app.models import Destination, DestinationPlace, Place

pytestmark = pytest.mark.integration


@pytest.fixture
def pipeline(db):
    config = IngestionConfig(user_agent="SyntheticIngestionTests/1.0 (offline fixtures)")
    return Pipeline(db, config, FixtureSource(config), FixtureEncoder())


def count(db, model):
    with db() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_full_pipeline_provenance_links_and_unchanged_replay(db, pipeline):
    first = pipeline.execute(force_refresh=True)
    calls = pipeline.encoder.calls
    assert first["new_embedding_vectors"] == calls
    assert first["places"] == first["destinations"] == 1
    assert first["minimum_count_gate"] is False  # Tiny synthetic fixture is not a coverage pass.
    assert count(db, DestinationPlace) == 1
    second = pipeline.execute(force_refresh=True)
    assert second["unchanged_entities"] == 2
    assert second["new_embedding_vectors"] == 0
    assert count(db, Place) == count(db, Destination) == 1
    assert pipeline.encoder.calls == calls
    with db() as session:
        assert session.scalar(select(DocumentEvidence))
        assert session.scalar(select(DocumentEmbedding)).content_hash
        source = session.scalar(select(SourceRecord).where(SourceRecord.provider == "wikipedia"))
        assert source.attribution["history_url"] and source.revision == "10"
        assert source.licence == "CC-BY-SA-4.0"


def test_fresh_records_skip_entity_and_embedding_work(db, pipeline):
    pipeline.execute()
    calls = pipeline.encoder.calls
    second = pipeline.execute()
    assert second["skipped_fresh"] == 2
    assert pipeline.encoder.calls == calls


def test_local_rebuild_preserves_source_freshness_and_is_idempotent(db, pipeline):
    pipeline.execute()
    with db() as session:
        freshness = {
            s.id: (s.fetched_at, s.next_refresh_at) for s in session.scalars(select(SourceRecord))
        }
    # No source adapter method may be used during a local template migration.
    pipeline.source = None
    pipeline.config = pipeline.config.model_copy(update={"template_version": "test-template-v3"})
    report = rebuild_publications(pipeline)
    assert report["places"] == report["destinations"] == 1
    assert report["source_requests"] == 0
    calls = pipeline.encoder.calls
    again = rebuild_publications(pipeline)
    assert again["new_embedding_vectors"] == 0
    assert pipeline.encoder.calls == calls
    with db() as session:
        assert freshness == {
            s.id: (s.fetched_at, s.next_refresh_at) for s in session.scalars(select(SourceRecord))
        }
        assert all(
            d.template_version == "test-template-v3"
            for d in session.scalars(
                select(SemanticDocument).where(SemanticDocument.published.is_(True))
            )
        )


def test_changed_revision_same_text_reuses_vectors(db, pipeline):
    pipeline.execute(force_refresh=True)
    calls = pipeline.encoder.calls
    pipeline.source.records["Q900001"]["lastrevid"] = 2
    pipeline.execute(force_refresh=True)
    assert pipeline.encoder.calls == calls
    with db() as session:
        source = session.scalar(select(SourceRecord).where(SourceRecord.external_id == "Q900001"))
        assert source.revision == "2"
        assert session.scalar(select(SourceAssertion).where(SourceAssertion.revision == "2"))


def test_embedding_failure_preserves_old_publication_and_resumes(db, pipeline):
    pipeline.execute(force_refresh=True)
    old_count = count(db, DocumentEmbedding)
    pipeline.source.records["Q900001"]["descriptions"]["en"]["value"] = (
        "Changed synthetic description"
    )
    pipeline.source.records["Q900001"]["lastrevid"] = 2
    pipeline.encoder.fail = True
    with pytest.raises(SourceFailure, match="interrupted"):
        pipeline.execute(force_refresh=True)
    assert count(db, DocumentEmbedding) == old_count
    with db() as session:
        run = session.scalar(select(IngestionRun).where(IngestionRun.status == "interrupted"))
        resume_id = run.id
        assert run.checkpoint["cursor"] == 1
        assert session.scalar(select(SemanticDocument).where(SemanticDocument.published.is_(True)))
    pipeline.encoder.fail = False
    result = pipeline.execute(resume_id, force_refresh=True)
    assert result["places"] == 1
    assert count(db, IngestionIssue) == 1


def test_missing_coordinates_quarantined_not_published(db, pipeline):
    pipeline.source.records["Q900001"]["claims"].pop("P625")
    pipeline.execute(force_refresh=True)
    assert count(db, Place) == 0
    assert count(db, IngestionIssue) == 1


def test_thin_findspot_does_not_become_a_cultural_recommendation(db, pipeline):
    thin = entity()
    thin["claims"].pop("P149")
    thin["claims"].pop("P571")
    with pytest.raises(ValueError, match="cultural depth"):
        pipeline.publish(normalize(thin, "place", "archaeological_site", {}, None))
    assert count(db, Place) == 0


def test_places_a_visitor_source_vouches_for_skip_the_depth_floor(db):
    # Live: Chinatown and Brick Lane Market, both in the travel guide, were withheld for
    # short Wikipedia excerpts. Other checks still apply.
    config = IngestionConfig(user_agent="SyntheticIngestionTests/1.0 (offline fixtures)")
    vouched = Pipeline(
        db,
        config,
        FixtureSource(config),
        FixtureEncoder(),
        extra=[{"qid": "Q900001", "category": "archaeological_site"}, {"qid": "bad"}],
    )
    assert vouched.extra == [{"qid": "Q900001", "category": "archaeological_site"}]
    thin = entity()
    thin["claims"].pop("P149")
    thin["claims"].pop("P571")
    vouched.publish(normalize(thin, "place", "archaeological_site", {}, None))
    assert count(db, Place) == 1


def test_revalidation_unpublishes_thin_legacy_records(db, pipeline):
    pipeline.execute(force_refresh=True)
    with db.begin() as session:
        source = session.scalar(select(SourceRecord).where(SourceRecord.external_id == "Q900001"))
        session.execute(
            SourceAssertion.__table__.update()
            .where(
                SourceAssertion.source_id == source.id,
                SourceAssertion.key.in_(["P149", "P571"]),
            )
            .values(value=[])
        )
        wiki = session.scalar(
            select(SourceRecord).where(
                SourceRecord.place_id == source.place_id,
                SourceRecord.provider == "wikipedia",
            )
        )
        excerpt = session.scalar(
            select(SourceAssertion).where(
                SourceAssertion.source_id == wiki.id,
                SourceAssertion.key == "excerpt",
            )
        )
        excerpt.value = "Thin synthetic findspot in a research dataset."
    result = revalidate_publications(db)
    assert result == {"retained": 0, "quarantined": 1}
    with db() as session:
        owner = session.scalar(select(Place))
        assert owner.status == "quarantined"
        assert not list(
            session.scalars(
                select(SemanticDocument).where(
                    SemanticDocument.place_id == owner.id,
                    SemanticDocument.published.is_(True),
                )
            )
        )


def test_close_distinct_entities_not_merged_and_source_conflict_rejected(db, pipeline):
    first = normalize(entity(), "place", "museum", {}, page())
    pipeline.publish(first)
    # Same name/coordinate is insufficient to merge separate Wikidata identities.
    second = normalize(entity("Q900002"), "place", "museum", {}, page(pageid=900002))
    pipeline.publish(second)
    assert count(db, Place) == 2
    conflicting = normalize(entity("Q900003"), "place", "museum", {}, page())
    with pytest.raises(ValueError, match="canonical identities"):
        pipeline.publish(conflicting)
    assert count(db, Place) == 2


def test_coordinate_conflict_keeps_old_location(db, pipeline):
    pipeline.execute(force_refresh=True)
    changed = entity()
    changed["claims"]["P625"][0]["mainsnak"]["datavalue"]["value"]["latitude"] = 51.6
    with pytest.raises(ValueError, match="Coordinate conflict"):
        pipeline.publish(normalize(changed, "place", "museum", {}, page()))
    with db() as session:
        assert session.scalar(select(Place)).latitude == 51.5


def test_rights_withdrawal_invalidates_derived_documents(db, pipeline):
    pipeline.execute(force_refresh=True)
    candidate = normalize(entity(), "place", "museum", {}, page())
    candidate.sources[1].permissions["embed"] = False
    with pytest.raises(ValueError, match="Licence"):
        pipeline.publish(candidate)
    with db() as session:
        owner = session.scalar(select(Place))
        docs = list(
            session.scalars(select(SemanticDocument).where(SemanticDocument.place_id == owner.id))
        )
        assert docs and not any(d.published for d in docs)


def test_missing_entity_requires_two_complete_runs(db, pipeline):
    pipeline.execute(force_refresh=True)
    del pipeline.source.records["Q900001"]
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)).status == "active"
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)).status == "retired"


def test_discovery_interruption_does_not_retire_anything(db, pipeline):
    pipeline.execute(force_refresh=True)
    pipeline.source.fail_discovery = True
    with pytest.raises(SourceFailure):
        pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)).status == "active"


def test_completed_resume_is_idempotent(db, pipeline):
    result = pipeline.execute(force_refresh=True)
    assert pipeline.execute(uuid.UUID(result["run_id"]), force_refresh=True) == result


def test_operator_contact_is_not_persisted(db, pipeline):
    # Original synthetic address; never use the real operator contact in a test fixture.
    pipeline.config = pipeline.config.model_copy(
        update={
            "user_agent": "SyntheticBot/1.0 (contact: example@example.invalid)",
        }
    )
    result = pipeline.execute(force_refresh=True)
    with db() as session:
        run = session.get(IngestionRun, uuid.UUID(result["run_id"]))
        assert run.configuration["user_agent"] == "configured-at-runtime"
        assert "example@example.invalid" not in str(run.configuration)
        assert "example@example.invalid" not in str(run.report)


def test_advisory_lock_prevents_overlapping_jobs(db, pipeline):
    engine = db.kw["bind"]
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(4284042026)"))
        try:
            with pytest.raises(SourceFailure, match="Another ingestion"):
                pipeline.execute()
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(4284042026)"))


def test_places_keep_popularity_and_attributed_image_with_source_claims(db, pipeline):
    pipeline.execute(force_refresh=True)
    with db() as session:
        place = session.scalar(select(Place))
        assert place.popularity == 1  # one sitelink in the synthetic entity
        assert place.image["author"] == "Synthetic Author"
        assert place.image["thumb_url"].startswith("https://upload.wikimedia.org/")
        source = session.scalar(
            select(SourceRecord).where(
                SourceRecord.provider == "wikidata", SourceRecord.place_id == place.id
            )
        )
        claims = {
            a.key: (a.value, a.pointer)
            for a in session.scalars(
                select(SourceAssertion).where(SourceAssertion.source_id == source.id)
            )
        }
        assert claims["sitelinks"] == (1, "sitelinks/count")
        assert claims["image"] == ("Synthetic fixture photo.jpg", "claims/P18")


def test_image_without_complete_attribution_is_not_stored(db, pipeline):
    pipeline.source.commons_images = lambda files: {}
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)).image is None
        # Stored as SQL NULL, not a JSON null that would count as "has an image".
        assert (
            session.scalar(select(func.count()).select_from(Place).where(Place.image.is_(None)))
            == 1
        )


def test_demolished_place_is_withdrawn_on_refresh(db, pipeline):
    pipeline.execute(force_refresh=True)
    gone = {
        "rank": "normal",
        "mainsnak": {"datavalue": {"value": {"time": "+1698-01-04T00:00:00Z"}}},
    }
    pipeline.source.records["Q900001"]["claims"]["P576"] = [gone]
    pipeline.source.records["Q900001"]["lastrevid"] = 2
    pipeline.execute(force_refresh=True)
    with db() as session:
        place = session.scalar(select(Place))
        assert place.status == "quarantined"
        published = session.scalars(
            select(SemanticDocument.published).where(SemanticDocument.place_id == place.id)
        ).all()
        assert published and not any(published)
        issue = session.scalar(
            select(IngestionIssue).where(IngestionIssue.external_id == "Q900001")
        )
        assert "P576" in issue.details


def test_listed_building_of_a_dissolved_institution_stays_published(db, pipeline):
    record = pipeline.source.records["Q900001"]
    claim = {
        "rank": "normal",
        "mainsnak": {"datavalue": {"value": {"time": "+1539-01-01T00:00:00Z"}}},
    }
    record["claims"]["P576"] = [claim]
    record["claims"]["P1435"] = [
        {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q15700818"}}}}
    ]
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)).status == "active"


def test_destroyed_structure_is_withdrawn_even_when_listed(db, pipeline):
    record = pipeline.source.records["Q900001"]
    listed = {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q219538"}}}}
    destroyed = {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q19860854"}}}}
    record["claims"]["P1435"] = [listed]
    record["claims"]["P31"].append(destroyed)
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert session.scalar(select(Place)) is None


@pytest.mark.parametrize(
    ("types", "kept"),
    [
        (["Q2202509"], False),  # a Roman city only: no single site
        (["Q33506", "Q708676"], True),  # a museum that is also a charity
        (["Q12280", "Q44665130"], False),  # a proposed (never built) bridge
        (["Q56242215", "Q1570262"], True),  # a cathedral whose interior is unfinished
        (["Q40244", "Q18608583"], False),  # a marathon: an event, not a place
    ],
)
def test_places_without_a_site_to_visit_are_not_published(db, pipeline, types, kept):
    record = pipeline.source.records["Q900001"]
    record["claims"]["P31"] = [
        {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": q}}}} for q in types
    ]
    pipeline.execute(force_refresh=True)
    with db() as session:
        assert (session.scalar(select(Place)) is not None) is kept
