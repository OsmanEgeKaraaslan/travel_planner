import math
import re
import time
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.chunking import sourced_chunks
from app.ingestion.contracts import (
    Candidate,
    Embeddings,
    IngestionConfig,
    SourceData,
    SourceFailure,
    digest,
)
from app.ingestion.normalize import Gone, cultural_support, normalize
from app.ingestion.sources import Wikimedia, entity_ids, statement_values
from app.knowledge import (
    DocumentEmbedding,
    DocumentEvidence,
    EmbeddingProfile,
    EntityTag,
    GuideListing,
    IngestionIssue,
    IngestionRun,
    SemanticDocument,
    SourceAssertion,
    SourceRecord,
)
from app.models import Destination, DestinationPlace, Place

LOCK_ID = 4284042026
QID = re.compile(r"Q[1-9][0-9]{0,11}")
# Guide listings that mark a place worth visiting: sights and activities, and markets
# (Brick Lane Market and Borough Market are "buy" listings).
GUIDE_WORTH = or_(
    GuideListing.kind.in_(("see", "do")),
    and_(GuideListing.kind == "buy", GuideListing.category == "market"),
)


def chunks(text_value: str) -> list[str]:
    """Sentence-oriented, conservatively bounded ingestion chunks; no semantic search."""
    pieces = re.split(r"(?<=[.!?])\s+|\n+", text_value)
    result, current = [], ""
    for piece in pieces:
        words = piece.split()
        # Long source sentences remain exact word excerpts, explicitly labeled shortened.
        fragments = [" ".join(words[i : i + 80]) for i in range(0, len(words), 80)]
        for fragment in fragments:
            combined = (current + " " + fragment).strip()
            if len(combined.split()) > 100 or len(combined) > 1000:
                if current:
                    result.append(current)
                current = fragment
            else:
                current = combined
    if current:
        result.append(current)
    return result


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    value = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6_371_000 * 2 * math.asin(min(1, math.sqrt(value)))


class Pipeline:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        config: IngestionConfig,
        source: Wikimedia,
        encoder: Embeddings,
        extra: list[dict[str, str]] | None = None,
    ):
        self.sessions, self.config, self.source, self.encoder = sessions, config, source, encoder
        # Requested places from `ingest gaps` ({"qid", "category"}); they pass every
        # check a discovered place passes.
        self.extra = [
            e for e in extra or [] if QID.fullmatch(e.get("qid", "")) and e.get("category")
        ]
        self._vouched: set[str] | None = None
        if encoder.name != config.embedding_profile or encoder.revision != config.model_revision:
            raise ValueError("Embedding profile does not match run configuration")

    def vouched(self) -> set[str]:
        """Places a visitor source vouches for: travel-guide listings and requested gaps.

        They skip the cultural-depth floor (live: Chinatown and Brick Lane Market, both
        in the Wikivoyage guide, were withheld for short Wikipedia excerpts). Licence,
        boundary, still-standing and type rules apply as usual.
        """
        if self._vouched is None:
            with self.sessions() as db:
                listed = db.scalars(
                    select(GuideListing.qid).where(GuideListing.qid.is_not(None), GUIDE_WORTH)
                ).all()
            self._vouched = {q for q in listed if q} | {e["qid"] for e in self.extra}
        return self._vouched

    def issue(self, run_id: uuid.UUID, external_id: str, kind: str, details: str) -> None:
        with self.sessions.begin() as db:
            existing = db.scalar(
                select(IngestionIssue).where(
                    IngestionIssue.run_id == run_id,
                    IngestionIssue.external_id == external_id,
                    IngestionIssue.kind == kind,
                )
            )
            if not existing:
                db.add(
                    IngestionIssue(
                        run_id=run_id, external_id=external_id, kind=kind, details=details[:1000]
                    )
                )

    def checkpoint(self, run_id: uuid.UUID, checkpoint: dict[str, Any]) -> None:
        with self.sessions.begin() as db:
            run = db.get(IngestionRun, run_id)
            assert run
            run.checkpoint = checkpoint.copy()

    def execute(
        self, resume: uuid.UUID | None = None, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        started = time.monotonic()
        engine = self.sessions.kw["bind"]
        # Session-level lock uses a dedicated connection, not a transaction held over network I/O.
        with engine.connect() as lock:
            if not lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}):
                raise SourceFailure("Another ingestion is running")
            try:
                return self._execute(resume, force_refresh, started)
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})

    def _execute(
        self, resume: uuid.UUID | None, force_refresh: bool, started: float
    ) -> dict[str, Any]:
        cpu_started = time.process_time()
        self.encoded_vectors = 0
        self.reused_vectors = 0
        configuration = self.config.model_dump(mode="json") | {"force_refresh": force_refresh}
        # Operator contact belongs in .env and request headers, never persisted run metadata.
        configuration["user_agent"] = "configured-at-runtime"
        configuration["publication_policy"] = "cultural-depth-v1"
        with self.sessions.begin() as db:
            if resume:
                run = db.get(IngestionRun, resume)
                original = dict(run.configuration) if run else {}
                revised = dict(configuration)
                original.pop("user_agent", None)
                revised.pop("user_agent", None)
                original.pop("maxlag", None)
                revised.pop("maxlag", None)
                if not run or original != revised:
                    raise ValueError("Resume requires the original configuration")
                # Correcting operator contact changes transport identity, not the data scope.
                run.configuration, run.configuration_hash = configuration, digest(configuration)
                if run.status == "completed":
                    return run.report
                run.status = "running"
            else:
                run = IngestionRun(
                    configuration=configuration, configuration_hash=digest(configuration)
                )
                db.add(run)
                db.flush()
            run_id, cp = run.id, dict(run.checkpoint)
        try:
            if self.config.wikipedia:
                self.source.wikipedia_rights()
            if "tasks" not in cp:
                ids = self.source.discover_destinations()
                cp = {
                    "tasks": [
                        {"qid": qid, "kind": "destination", "category": "city"} for qid in ids
                    ],
                    "category_cursor": 0,
                    "cursor": 0,
                    "published": 0,
                    "unchanged": 0,
                    "skipped_fresh": 0,
                    "missing": [],
                    "bounded_categories": [],
                }
                self.checkpoint(run_id, cp)
            categories = list(self.config.categories)
            while cp["category_cursor"] < len(categories):
                category = categories[cp["category_cursor"]]
                ids, more = self.source.discover_places(category)
                seen = {task["qid"] for task in cp["tasks"]}
                for qid in ids:
                    if qid not in seen:
                        cp["tasks"].append({"qid": qid, "kind": "place", "category": category})
                        seen.add(qid)
                if sum(task["kind"] == "place" for task in cp["tasks"]) > self.config.max_places:
                    raise SourceFailure(
                        "Candidate ceiling reached; increase reviewed scope granularity"
                    )
                if more:
                    cp["bounded_categories"].append(category)
                cp["category_cursor"] += 1
                self.checkpoint(run_id, cp)
            if not cp.get("guide_appended"):
                # Places the Wikivoyage guide lists but discovery did not find (live: HMS
                # Belfast is typed a ship, Sky Garden a garden in a building). They pass
                # the same checks as discovered places; nothing else is trusted.
                with self.sessions() as db:
                    seen = {task["qid"] for task in cp["tasks"]}
                    for qid, category in db.execute(
                        select(GuideListing.qid, GuideListing.category)
                        .where(
                            GuideListing.qid.is_not(None),
                            GuideListing.latitude.is_not(None),
                            GUIDE_WORTH,
                        )
                        .order_by(GuideListing.qid)
                    ).all():
                        if qid in seen or category not in self.config.categories:
                            continue
                        cp["tasks"].append({"qid": qid, "kind": "place", "category": category})
                        seen.add(qid)
                cp["guide_appended"] = True
                self.checkpoint(run_id, cp)
            if not cp.get("extra_appended"):
                seen = {task["qid"] for task in cp["tasks"]}
                for row in self.extra:
                    if row["qid"] not in seen and row["category"] in self.config.categories:
                        cp["tasks"].append(
                            {"qid": row["qid"], "kind": "place", "category": row["category"]}
                        )
                        seen.add(row["qid"])
                cp["extra_appended"] = True
                self.checkpoint(run_id, cp)
            if not cp.get("known_appended"):
                # Due known IDs refresh even if removed from a later discovery result.
                with self.sessions() as db:
                    seen = {task["qid"] for task in cp["tasks"]}
                    for src in db.scalars(
                        select(SourceRecord).where(SourceRecord.provider == "wikidata")
                    ):
                        if src.external_id in seen or (
                            not force_refresh and src.next_refresh_at > datetime.now(UTC)
                        ):
                            continue
                        place = db.get(Place, src.place_id) if src.place_id else None
                        cp["tasks"].append(
                            {
                                "qid": src.external_id,
                                "kind": "place" if place else "destination",
                                "category": place.primary_category if place else "city",
                            }
                        )
                cp["known_appended"] = True
                self.checkpoint(run_id, cp)
            while cp["cursor"] < len(cp["tasks"]):
                if time.monotonic() - started > self.config.max_seconds:
                    raise SourceFailure("Ingestion deadline reached; resume this run")
                batch = cp["tasks"][cp["cursor"] : cp["cursor"] + 50]
                if not force_refresh:
                    with self.sessions() as db:
                        fresh = set(
                            db.scalars(
                                select(SourceRecord.external_id).where(
                                    SourceRecord.provider == "wikidata",
                                    SourceRecord.status == "active",
                                    SourceRecord.next_refresh_at > datetime.now(UTC),
                                )
                            )
                        )
                    active = [task for task in batch if task["qid"] not in fresh]
                else:
                    active = batch
                entities = self.source.entities([t["qid"] for t in active]) if active else {}
                if active:
                    self.source.resolve_labels(entities)
                country_codes = self.country_codes(entities)
                pages = {}
                titles = list(
                    dict.fromkeys(
                        entity.get("sitelinks", {}).get("enwiki", {}).get("title")
                        for entity in entities.values()
                    )
                )
                titles = [title for title in titles if title]
                if self.config.wikipedia:
                    for start in range(0, len(titles), 20):
                        pages.update(self.source.wikipedia_pages(titles[start : start + 20]))
                files = [
                    value
                    for entity in entities.values()
                    for value in statement_values(entity, "P18")[:1]
                    if isinstance(value, str)
                ]
                images = self.source.commons_images(files) if files else {}
                for task in batch:
                    qid = task["qid"]
                    if qid not in entities:
                        cp["skipped_fresh"] += 1
                    elif "missing" in entities[qid]:
                        cp["missing"].append(qid)
                    else:
                        entity = entities[qid]
                        title = entity.get("sitelinks", {}).get("enwiki", {}).get("title")
                        try:
                            candidate = normalize(
                                entity,
                                task["kind"],
                                task["category"],
                                self.source.labels,
                                pages.get(title),
                                country_codes=country_codes,
                            )
                            if candidate.image_file:
                                candidate.image = images.get(candidate.image_file)
                            outcome = self.publish(candidate)
                            cp[outcome] += 1
                        except Gone as exc:
                            # Already-published places are withdrawn, not just skipped.
                            self.quarantine_existing(qid)
                            self.issue(run_id, qid, "quarantined", str(exc))
                        except (ValueError, KeyError) as exc:
                            self.issue(run_id, qid, "quarantined", str(exc))
                        except Exception as exc:
                            self.issue(run_id, qid, "publication_failed", type(exc).__name__)
                            # Resume retries this item after an embedding/publication failure.
                            raise
                    cp["cursor"] += 1
                    self.checkpoint(run_id, cp)
            self.confirm_missing(run_id, cp["missing"])
            report = self.report(run_id, cp)
            report.update(
                {
                    "seconds": round(time.monotonic() - started, 2),
                    "source_requests": self.source.requests,
                    "source_bytes": self.source.bytes,
                    "source_retries": self.source.retries,
                    "paid_api_cost_usd": 0,
                    "new_embedding_vectors": self.encoded_vectors,
                    "reused_embedding_vectors": self.reused_vectors,
                    "cpu_seconds": round(time.process_time() - cpu_started, 2),
                }
            )
            with self.sessions.begin() as db:
                run = db.get(IngestionRun, run_id)
                assert run
                run.report, run.status, run.finished_at = report, "completed", datetime.now(UTC)
            return report
        except BaseException as exc:
            with self.sessions.begin() as db:
                run = db.get(IngestionRun, run_id)
                assert run
                run.status = "interrupted"
                run.report = {
                    "run_id": str(run_id),
                    "error": type(exc).__name__,
                    "message": str(exc)[:300],
                }
            raise SourceFailure(f"Run {run_id} interrupted: {exc}") from exc

    def country_codes(self, entities: dict[str, Any]) -> dict[str, str]:
        countries = sorted(
            {qid for entity in entities.values() for qid in entity_ids(entity, "P17")}
        )
        result = {}
        for start in range(0, len(countries), 50):
            for qid, country in self.source.entities(countries[start : start + 50]).items():
                codes = statement_values(country, "P297")
                if codes and isinstance(codes[0], str) and len(codes[0]) == 2:
                    result[qid] = codes[0]
        return result

    def publish(self, candidate: Candidate, *, refresh_observed: bool = True) -> str:
        if candidate.kind == "place":
            west, south, east, north = self.config.bbox
            if not west <= candidate.longitude <= east or not south <= candidate.latitude <= north:
                raise ValueError("Place is outside reviewed London boundary")
        if not all(
            all(src.permissions.get(use, False) for use in ("display", "cache", "embed"))
            and src.licence in {"CC0-1.0", "CC-BY-SA-4.0"}
            for src in candidate.sources
        ):
            self.restrict(candidate)
            raise ValueError("Licence/permissions do not permit publication")
        excerpt = next(
            (
                str(src.claims.get("excerpt", ""))
                for src in candidate.sources
                if src.provider == "wikipedia"
            ),
            "",
        )
        if (
            candidate.kind == "place"
            and candidate.qid not in self.vouched()
            and not cultural_support(candidate.sources[0].claims, excerpt)
        ):
            self.quarantine_existing(candidate.qid)
            raise ValueError("Insufficient supported cultural depth; not published")
        prepared = sourced_chunks(candidate, getattr(self.encoder, "token_count", None))
        new_texts = [chunk.text for chunk in prepared]
        fingerprint = digest(
            {
                "texts": new_texts,
                "template": self.config.template_version,
                "sources": [src.model_dump(mode="json") for src in candidate.sources],
                "tags": candidate.tags,
                "image": candidate.image,
            }
        )
        # Encoding happens outside a transaction. If it fails no source/document state changes.
        with self.sessions() as db:
            old = db.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == "wikidata", SourceRecord.external_id == candidate.qid
                )
            )
            published = None
            if old:
                owner_condition = (
                    SemanticDocument.place_id == old.place_id
                    if old.place_id
                    else SemanticDocument.destination_id == old.destination_id
                )
                published = db.scalar(
                    select(SemanticDocument.id)
                    .where(
                        owner_condition,
                        SemanticDocument.published.is_(True),
                    )
                    .limit(1)
                )
            if old and published and old.status == "active" and old.payload_hash == fingerprint:
                if not refresh_observed:
                    return "unchanged"
                with self.sessions.begin() as update:
                    for data in candidate.sources:
                        src = update.scalar(
                            select(SourceRecord).where(
                                SourceRecord.provider == data.provider,
                                SourceRecord.external_id == data.external_id,
                            )
                        )
                        assert src
                        src.fetched_at = datetime.now(UTC)
                        src.next_refresh_at = datetime.now(UTC) + timedelta(
                            days=self.config.refresh_days
                        )
                        src.missing_count = 0
                return "unchanged"
            reusable = {}
            if old:
                condition = (
                    SemanticDocument.place_id == old.place_id
                    if old.place_id
                    else SemanticDocument.destination_id == old.destination_id
                )
                for embedding in db.scalars(
                    select(DocumentEmbedding)
                    .join(
                        SemanticDocument,
                        DocumentEmbedding.document_id == SemanticDocument.id,
                    )
                    .join(EmbeddingProfile)
                    .where(condition, EmbeddingProfile.name == self.encoder.name)
                ):
                    reusable[embedding.content_hash] = list(embedding.vector)
        vectors = []
        for text_value in new_texts:
            if digest(text_value) in reusable:
                vectors.append(reusable[digest(text_value)])
                self.reused_vectors = getattr(self, "reused_vectors", 0) + 1
            else:
                try:
                    encoded = self.encoder.encode([text_value])
                    vectors.extend(encoded)
                    self.encoded_vectors = getattr(self, "encoded_vectors", 0) + len(encoded)
                except Exception as exc:
                    raise SourceFailure(
                        "Local embedding failed; existing publication preserved"
                    ) from exc
        if len(vectors) != len(new_texts) or any(
            len(v) != 384 or not all(math.isfinite(x) for x in v) for v in vectors
        ):
            raise SourceFailure("Embedding output has invalid shape/values")
        now = datetime.now(UTC)
        with self.sessions.begin() as db:
            source = db.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == "wikidata", SourceRecord.external_id == candidate.qid
                )
            )
            owner = None
            if source:
                owner = (
                    db.get(Place, source.place_id)
                    if source.place_id
                    else db.get(Destination, source.destination_id)
                )
                if (
                    owner
                    and distance(
                        (owner.latitude or 0, owner.longitude or 0),
                        (candidate.latitude, candidate.longitude),
                    )
                    > 500
                ):
                    raise ValueError(
                        "Coordinate conflict >500 m requires review; previous record preserved"
                    )
            if owner is None:
                if candidate.kind == "place":
                    owner = Place(
                        name=candidate.name,
                        primary_category=candidate.category,
                        latitude=candidate.latitude,
                        longitude=candidate.longitude,
                    )
                else:
                    owner = Destination(
                        name=candidate.name,
                        slug=candidate.qid.lower(),
                        kind="city",
                        country_code=candidate.country_code,
                        timezone=candidate.timezone,
                        latitude=candidate.latitude,
                        longitude=candidate.longitude,
                        coverage="planning_supported"
                        if candidate.qid == "Q84"
                        else "discovery_only",
                    )
                db.add(owner)
                db.flush()
            if isinstance(owner, Place) != (candidate.kind == "place"):
                raise ValueError("Entity type conflict; explicit identity review required")
            owner.name, owner.latitude, owner.longitude = (
                candidate.name,
                candidate.latitude,
                candidate.longitude,
            )
            owner.status = "active"
            if isinstance(owner, Place):
                owner.popularity = candidate.popularity
                owner.image = candidate.image
            owner_fields = (
                {"place_id": owner.id} if isinstance(owner, Place) else {"destination_id": owner.id}
            )
            condition = (
                SemanticDocument.place_id == owner.id
                if isinstance(owner, Place)
                else SemanticDocument.destination_id == owner.id
            )
            assertions, manifest = [], []
            assertion_map = {}
            for source_index, data in enumerate(candidate.sources):
                src = db.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == data.provider,
                        SourceRecord.external_id == data.external_id,
                    )
                )
                if src and (
                    (src.place_id and src.place_id != owner.id)
                    or (src.destination_id and src.destination_id != owner.id)
                ):
                    raise ValueError(
                        "Shared source has conflicting canonical identities; not auto-merged"
                    )
                if src is None:
                    src = SourceRecord(
                        provider=data.provider, external_id=data.external_id, **owner_fields
                    )
                    db.add(src)
                src.revision, src.canonical_url = data.revision, data.url
                src.modified_at = data.modified_at
                if refresh_observed or src.fetched_at is None:
                    src.fetched_at = now
                    src.next_refresh_at = now + timedelta(days=self.config.refresh_days)
                src.payload_hash = (
                    fingerprint if data.provider == "wikidata" else digest(data.claims)
                )
                src.licence, src.licence_url = data.licence, data.licence_url
                src.attribution, src.permissions, src.status, src.missing_count = (
                    data.attribution,
                    data.permissions,
                    "active",
                    0,
                )
                db.flush()
                for key, value in data.claims.items():
                    assertion = db.scalar(
                        select(SourceAssertion).where(
                            SourceAssertion.source_id == src.id,
                            SourceAssertion.revision == data.revision,
                            SourceAssertion.key == key,
                        )
                    )
                    if assertion is None:
                        assertion = SourceAssertion(
                            source_id=src.id,
                            revision=data.revision,
                            key=key,
                            value=value,
                            pointer=data.pointers[key],
                            observed_at=now,
                        )
                        db.add(assertion)
                        db.flush()
                    elif assertion.value != value:
                        raise ValueError(
                            "Source revision reused with conflicting assertion content"
                        )
                    assertions.append(assertion)
                    assertion_map[source_index, key] = assertion
                manifest.append(
                    {
                        "source_id": str(src.id),
                        "provider": data.provider,
                        "revision": data.revision,
                        "url": data.url,
                        "licence": data.licence,
                        "licence_url": data.licence_url,
                        "attribution": data.attribution,
                    }
                )
            for doc in db.scalars(
                select(SemanticDocument).where(condition, SemanticDocument.published.is_(True))
            ):
                doc.published = False
            profile = db.scalar(
                select(EmbeddingProfile).where(EmbeddingProfile.name == self.encoder.name)
            )
            if profile is None:
                profile = EmbeddingProfile(
                    name=self.encoder.name,
                    model="BAAI/bge-small-en-v1.5",
                    revision=self.encoder.revision,
                    dimension=384,
                    configuration={
                        "pooling": "cls",
                        "normalized": True,
                        "query_prefix": "Represent this sentence for searching relevant passages: ",
                    },
                )
                db.add(profile)
                db.flush()
            for chunk, vector in zip(prepared, vectors, strict=True):
                text_value = chunk.text
                linked = [assertion_map[ref] for ref in sorted(chunk.references)]
                source_ids = {str(a.source_id) for a in linked}
                doc = SemanticDocument(
                    **owner_fields,
                    text=text_value,
                    content_hash=digest(text_value),
                    template_version=self.config.template_version,
                    manifest=[m for m in manifest if m["source_id"] in source_ids],
                    published=True,
                )
                db.add(doc)
                db.flush()
                db.add(
                    DocumentEmbedding(
                        document_id=doc.id,
                        profile_id=profile.id,
                        content_hash=doc.content_hash,
                        vector=vector,
                    )
                )
                db.add_all(
                    [DocumentEvidence(document_id=doc.id, assertion_id=a.id) for a in linked]
                )
            tag_condition = (
                EntityTag.place_id == owner.id
                if isinstance(owner, Place)
                else EntityTag.destination_id == owner.id
            )
            db.execute(delete(EntityTag).where(tag_condition))
            for tag in candidate.tags:
                assertion = next((a for a in assertions if a.key == tag["key"]), None)
                if assertion:
                    db.add(
                        EntityTag(
                            **owner_fields,
                            kind=tag["kind"],
                            external_id=tag["external_id"],
                            label=tag["label"][:200],
                            assertion_id=assertion.id,
                        )
                    )
            if isinstance(owner, Place):
                london_source = db.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == "wikidata", SourceRecord.external_id == "Q84"
                    )
                )
                if london_source and london_source.destination_id:
                    identity = (london_source.destination_id, owner.id)
                    if not db.get(DestinationPlace, identity):
                        db.add(
                            DestinationPlace(
                                destination_id=identity[0], place_id=identity[1], is_primary=True
                            )
                        )
            return "published"

    def restrict(self, candidate: Candidate) -> None:
        with self.sessions.begin() as db:
            src = db.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == "wikidata", SourceRecord.external_id == candidate.qid
                )
            )
            if src:
                src.status = "restricted"
                condition = (
                    SemanticDocument.place_id == src.place_id
                    if src.place_id
                    else SemanticDocument.destination_id == src.destination_id
                )
                for doc in db.scalars(select(SemanticDocument).where(condition)):
                    doc.published = False

    def quarantine_existing(self, qid: str) -> None:
        with self.sessions.begin() as db:
            source = db.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == "wikidata",
                    SourceRecord.external_id == qid,
                )
            )
            if source and source.place_id:
                owner = db.get(Place, source.place_id)
                assert owner
                owner.status = "quarantined"
                for document in db.scalars(
                    select(SemanticDocument).where(
                        SemanticDocument.place_id == owner.id,
                    )
                ):
                    document.published = False

    def confirm_missing(self, run_id: uuid.UUID, ids: list[str]) -> None:
        # Called only after all tasks succeed. Failure earlier cannot retire records.
        with self.sessions.begin() as db:
            run = db.get(IngestionRun, run_id)
            assert run
            if run.checkpoint.get("missing_confirmed"):
                return
            for qid in set(ids):
                src = db.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == "wikidata", SourceRecord.external_id == qid
                    )
                )
                if src:
                    src.missing_count += 1
                    if src.missing_count >= 2:
                        src.status = "missing"
                        owner = (
                            db.get(Place, src.place_id)
                            if src.place_id
                            else db.get(Destination, src.destination_id)
                        )
                        if owner:
                            owner.status = "retired"
                        condition = (
                            SemanticDocument.place_id == src.place_id
                            if src.place_id
                            else SemanticDocument.destination_id == src.destination_id
                        )
                        for doc in db.scalars(select(SemanticDocument).where(condition)):
                            doc.published = False
            run.checkpoint = run.checkpoint | {"missing_confirmed": True}

    def report(self, run_id: uuid.UUID, cp: dict[str, Any]) -> dict[str, Any]:
        with self.sessions() as db:
            places = list(
                db.scalars(
                    select(Place).where(
                        Place.status == "active",
                        Place.id.in_(
                            select(SemanticDocument.place_id).where(
                                SemanticDocument.published.is_(True),
                            )
                        ),
                    )
                )
            )
            destinations = list(
                db.scalars(
                    select(Destination).where(
                        Destination.status == "active",
                        Destination.id.in_(
                            select(SemanticDocument.destination_id).where(
                                SemanticDocument.published.is_(True)
                            ),
                        ),
                    )
                )
            )
            counts = dict(Counter(p.primary_category for p in places))
            sample = []
            for src in db.scalars(
                select(SourceRecord)
                .where(
                    SourceRecord.provider == "wikidata",
                    SourceRecord.place_id.in_([p.id for p in places]),
                )
                .order_by(SourceRecord.external_id)
                .limit(30)
            ):
                docs = list(
                    db.scalars(
                        select(SemanticDocument)
                        .where(
                            SemanticDocument.place_id == src.place_id,
                            SemanticDocument.published.is_(True),
                        )
                        .order_by(SemanticDocument.created_at, SemanticDocument.id)
                    )
                )
                sample.append(
                    {
                        "qid": src.external_id,
                        "text": "\n".join(d.text for d in docs),
                        "sources": list(
                            {
                                (m["source_id"], m["revision"]): m
                                for doc in docs
                                for m in doc.manifest
                            }.values()
                        ),
                    }
                )
            return {
                "run_id": str(run_id),
                "places": len(places),
                "destinations": len(destinations),
                "categories": counts,
                "published_entities_this_run": cp["published"],
                "unchanged_entities": cp["unchanged"],
                "skipped_fresh": cp["skipped_fresh"],
                "bounded_categories": cp["bounded_categories"],
                "discovery_complete": not cp["bounded_categories"],
                "minimum_count_gate": len(places) >= 150
                and len(destinations) >= 15
                and len(counts) >= 5,
                "quality_review_required": True,
                "quality_sample": sample,
            }


def revalidate_publications(sessions: sessionmaker[Session]) -> dict[str, int]:
    """Reapply the evidence floor to an older local catalogue without adding facts."""
    counts = {"retained": 0, "quarantined": 0}
    engine = sessions.kw["bind"]
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}):
            raise SourceFailure("Another ingestion is running")
        try:
            with sessions.begin() as db:
                for owner in db.scalars(select(Place).where(Place.status == "active")):
                    sources = list(
                        db.scalars(select(SourceRecord).where(SourceRecord.place_id == owner.id))
                    )
                    claims: dict[str, Any] = {}
                    excerpt = ""
                    for source in sources:
                        values = {
                            a.key: a.value
                            for a in db.scalars(
                                select(SourceAssertion).where(
                                    SourceAssertion.source_id == source.id,
                                    SourceAssertion.revision == source.revision,
                                )
                            )
                        }
                        if source.provider == "wikidata":
                            claims = values
                        elif source.provider == "wikipedia":
                            excerpt = str(values.get("excerpt", ""))
                    if cultural_support(claims, excerpt):
                        counts["retained"] += 1
                    else:
                        owner.status = "quarantined"
                        for document in db.scalars(
                            select(SemanticDocument).where(
                                SemanticDocument.place_id == owner.id,
                            )
                        ):
                            document.published = False
                        counts["quarantined"] += 1
            return counts
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})


def rebuild_publications(pipeline: Pipeline) -> dict[str, Any]:
    """Rebuild only published records from their stored cited revisions; no network reads."""
    engine = pipeline.sessions.kw["bind"]
    started = time.monotonic()
    pipeline.encoded_vectors, pipeline.reused_vectors = 0, 0
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}):
            raise SourceFailure("Another ingestion is running")
        try:
            with pipeline.sessions.begin() as db:
                documents = list(
                    db.scalars(
                        select(SemanticDocument).where(
                            SemanticDocument.published.is_(True),
                        )
                    )
                )
                # Individual chunks now cite only their own sources. Rebuilding
                # requires the union for the whole owner, never the last chunk.
                owners: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
                for document in documents:
                    entries = owners.setdefault((document.place_id, document.destination_id), [])
                    for entry in document.manifest:
                        if entry not in entries:
                            entries.append(entry)
                configuration = {
                    "operation": "local-rebuild",
                    "template_version": pipeline.config.template_version,
                }
                new_run = IngestionRun(
                    configuration=configuration, configuration_hash=digest(configuration)
                )
                db.add(new_run)
                db.flush()
                run_id = new_run.id
            cp: dict[str, Any] = {
                "cursor": 0,
                "published": 0,
                "unchanged": 0,
                "skipped_fresh": 0,
                "bounded_categories": [],
            }
            for (place_id, destination_id), manifest in owners.items():
                with pipeline.sessions() as db:
                    owner = (
                        db.get(Place, place_id) if place_id else db.get(Destination, destination_id)
                    )
                    assert owner
                    data_sources = []
                    for entry in sorted(manifest, key=lambda item: item["provider"]):
                        source = db.get(SourceRecord, uuid.UUID(entry["source_id"]))
                        assert source
                        assertions = list(
                            db.scalars(
                                select(SourceAssertion).where(
                                    SourceAssertion.source_id == source.id,
                                    SourceAssertion.revision == entry["revision"],
                                )
                            )
                        )
                        data_sources.append(
                            SourceData(
                                provider=source.provider,
                                external_id=source.external_id,
                                revision=entry["revision"],
                                url=entry["url"],
                                modified_at=source.modified_at,
                                licence=source.licence,
                                licence_url=source.licence_url,
                                attribution=source.attribution,
                                permissions=source.permissions,
                                claims={a.key: a.value for a in assertions},
                                pointers={a.key: a.pointer for a in assertions},
                            )
                        )
                    tags = list(
                        db.scalars(
                            select(EntityTag).where(
                                EntityTag.place_id == place_id
                                if place_id
                                else EntityTag.destination_id == destination_id,
                            )
                        )
                    )
                    tag_values = []
                    for tag in tags:
                        assertion = db.get(SourceAssertion, tag.assertion_id)
                        assert assertion
                        tag_values.append(
                            {
                                "kind": tag.kind,
                                "external_id": tag.external_id,
                                "label": tag.label,
                                "key": assertion.key,
                            }
                        )
                    candidate = Candidate(
                        qid=data_sources[0].external_id,
                        kind="place" if place_id else "destination",
                        category=owner.primary_category if isinstance(owner, Place) else "city",
                        name=owner.name,
                        latitude=owner.latitude,
                        longitude=owner.longitude,
                        country_code=owner.country_code if isinstance(owner, Destination) else "GB",
                        timezone=owner.timezone
                        if isinstance(owner, Destination)
                        else "Europe/London",
                        sources=data_sources,
                        tags=tag_values,
                    )
                cp[pipeline.publish(candidate, refresh_observed=False)] += 1
                cp["cursor"] += 1
                pipeline.checkpoint(run_id, cp)
            report = pipeline.report(run_id, cp)
            report.update(
                {
                    "operation": "local-rebuild",
                    "discovery_performed": False,
                    "discovery_complete": False,
                    "source_requests": 0,
                    "new_embedding_vectors": pipeline.encoded_vectors,
                    "reused_embedding_vectors": pipeline.reused_vectors,
                    "seconds": round(time.monotonic() - started, 2),
                    "paid_api_cost_usd": 0,
                }
            )
            with pipeline.sessions.begin() as db:
                run = db.get(IngestionRun, run_id)
                assert run
                run.status, run.report, run.finished_at = "completed", report, datetime.now(UTC)
            return report
        except BaseException:
            if "run_id" in locals():
                with pipeline.sessions.begin() as db:
                    run = db.get(IngestionRun, run_id)
                    assert run
                    run.status = "interrupted"
            raise
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
