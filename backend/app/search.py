"""Bounded exact retrieval over published, licensed evidence; no model-generated facts."""

import json
import math
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.embedding_cache import EmbeddingCache
from app.execution import Deadline, ExecutionTimeout
from app.ingestion.contracts import MODEL_REVISION
from app.ingestion.embeddings import REPOSITORY, LocalBGE
from app.search_contracts import DestinationSearch, Evidence, PlaceSearch, SearchHit, SearchResponse
from app.telemetry import DISABLED, Telemetry, observed

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
PROFILE = "bge-small-en-v1.5-cls-v1"


class QueryVectors(Protocol):
    name: str
    revision: str

    def encode_query(self, query: str) -> list[float]: ...
    def token_count(self, value: str) -> int: ...


class QueryEncoder:
    name = PROFILE
    revision = MODEL_REVISION

    def __init__(
        self,
        directory: Path,
        *,
        telemetry: Telemetry = DISABLED,
        cache_capacity: int = 256,
        cache_ttl_seconds: int = 600,
    ):
        from tokenizers import Tokenizer

        self.model = LocalBGE(directory)
        self.counter = Tokenizer.from_str(self.model.tokenizer.to_str())
        self.counter.no_truncation()
        self.counter.no_padding()
        self.lock = threading.Lock()
        self.telemetry = telemetry
        self.cache = EmbeddingCache(cache_capacity, cache_ttl_seconds)
        self.encode_query("cultural history")  # Explicit warm-up, no downloads.

    def encode_query(self, query: str) -> list[float]:
        return self.encode_checked(query, lambda: None)

    @contextmanager
    def guarded_lock(self, check: Callable[[], None]) -> Iterator[None]:
        while not self.lock.acquire(timeout=0.05):
            check()
        try:
            check()
            yield
            check()
        finally:
            self.lock.release()

    def encode_checked(self, query: str, check: Callable[[], None]) -> list[float]:
        telemetry = getattr(self, "telemetry", DISABLED)
        cache: EmbeddingCache | None = getattr(self, "cache", None)
        with telemetry.span(
            "retrieval.encode", profile=self.name, model_revision=self.revision
        ) as span:
            check()
            namespace = (
                f"{self.name}:{self.revision}:{QUERY_PREFIX}:{id(getattr(self, 'model', None))}"
            )
            key, status = cache.key(query, namespace) if cache else (None, "disabled")
            cached = cache.get(key) if cache else None
            if cached is not None:
                check()
                span.set(
                    cache_status="hit", cache_entries=cache.snapshot()["entries"] if cache else 0
                )
                return cached
            with self.guarded_lock(check):
                # Concurrent identical misses share the already-serialized encoder.
                cached = cache.get(key) if cache else None
                if cached is not None:
                    span.set(cache_status="wait_hit")
                    return cached
                vector = self.model.encode([QUERY_PREFIX + " ".join(query.split())])[0]
                check()
                if not valid_vector(vector):
                    raise ValueError("Invalid query embedding")
                if cache:
                    cache.put(key, vector)
                span.set(
                    cache_status=status, cache_entries=cache.snapshot()["entries"] if cache else 0
                )
                return vector

    def count_checked(self, value: str, check: Callable[[], None]) -> int:
        with self.guarded_lock(check):
            return len(self.counter.encode(value).ids)

    def token_count(self, value: str) -> int:
        with self.lock:
            return len(self.counter.encode(value).ids)


def valid_vector(vector: list[float]) -> bool:
    return (
        len(vector) == 384
        and all(math.isfinite(v) for v in vector)
        and abs(sum(v * v for v in vector) - 1) < 0.002
    )


def eligible_sql(request: PlaceSearch | DestinationSearch) -> tuple[str, dict[str, Any]]:
    place = isinstance(request, PlaceSearch)
    owner = "places" if place else "destinations"
    owner_key = "place_id" if place else "destination_id"
    country = "membership.country_code" if place else "o.country_code"
    conditions = [
        "d.published",
        "d.language = :language",
        "o.status = 'active'",
        "wd.status = 'active'",
        "jsonb_array_length(d.manifest)>0",
        "EXISTS (SELECT 1 FROM document_evidence de WHERE de.document_id=d.id)",
        """NOT EXISTS (
            SELECT 1 FROM document_evidence de
            JOIN source_assertions a ON a.id=de.assertion_id
            JOIN source_records s ON s.id=a.source_id
            WHERE de.document_id=d.id AND (
                s.place_id IS DISTINCT FROM d.place_id OR
                s.destination_id IS DISTINCT FROM d.destination_id OR
                NOT EXISTS (SELECT 1 FROM jsonb_array_elements(d.manifest) m
                  WHERE m->>'source_id'=s.id::text AND m->>'revision'=a.revision)
            )
        )""",
    ]
    params: dict[str, Any] = {"language": request.language, "query": request.query}
    if place:
        conditions.append("o.merged_into_id IS NULL")
    if request.exclude_ids:
        conditions.append("NOT (o.id = ANY(CAST(:exclude_ids AS uuid[])))")
        params["exclude_ids"] = [str(v) for v in request.exclude_ids]
    if request.country_codes:
        conditions.append(f"{country} = ANY(CAST(:countries AS text[]))")
        params["countries"] = request.country_codes
    if request.tag_ids:
        conditions.append(
            f"EXISTS (SELECT 1 FROM entity_tags tag WHERE tag.{owner_key}=o.id "
            "AND tag.external_id = ANY(CAST(:tags AS text[])))"
        )
        params["tags"] = request.tag_ids
    if isinstance(request, PlaceSearch):
        for key, values, operator in (
            ("categories", request.categories, "="),
            ("exclude_categories", request.exclude_categories, "<>"),
        ):
            if values:
                comparison = f"o.primary_category = ANY(CAST(:{key} AS text[]))"
                conditions.append(comparison if operator == "=" else f"NOT ({comparison})")
                params[key] = values
        if request.destination_id:
            conditions.append(
                "EXISTS (SELECT 1 FROM destination_places dp JOIN destinations dest "
                "ON dest.id=dp.destination_id AND dest.status='active' WHERE dp.place_id=o.id "
                "AND dp.destination_id=:destination AND dp.relationship='within')"
            )
            params["destination"] = request.destination_id
    elif request.coverage:
        conditions.append("o.coverage=:coverage")
        params["coverage"] = request.coverage
    if request.bounds:
        b = request.bounds
        params.update(west=b.west, east=b.east, south=b.south, north=b.north)
        longitude = (
            "o.longitude BETWEEN :west AND :east"
            if b.west <= b.east
            else "(o.longitude>=:west OR o.longitude<=:east)"
        )
        conditions.extend(["o.latitude BETWEEN :south AND :north", longitude])
    distance = "NULL::double precision"
    if request.radius:
        r = request.radius
        angle = r.km / 6371.0088
        delta_lat = math.degrees(angle)
        crosses_pole = abs(r.latitude) + delta_lat >= 90
        delta_lon = (
            180
            if crosses_pole
            else math.degrees(
                math.asin(min(1, math.sin(angle) / math.cos(math.radians(r.latitude))))
            )
        )
        params.update(
            lat=r.latitude,
            lon=r.longitude,
            km=r.km,
            lat_min=max(-90, r.latitude - delta_lat),
            lat_max=min(90, r.latitude + delta_lat),
            delta_lon=delta_lon,
        )
        conditions.extend(
            [
                "o.latitude BETWEEN :lat_min AND :lat_max",
                "abs(mod(CAST(o.longitude - :lon + 540 AS numeric),360)-180)<=:delta_lon",
            ]
        )
        distance = (
            "6371.0088*2*asin(sqrt(least(1.0,greatest(0.0,"
            "power(sin(radians(o.latitude - :lat)/2),2)+"
            "cos(radians(:lat))*cos(radians(o.latitude))*"
            "power(sin(radians(o.longitude - :lon)/2),2)))))"
        )
        conditions.append(f"({distance}) <= :km")
    # Validate current permissions as well as the immutable attribution manifest: every
    # manifest entry needs a currently permitted source; a missing source or any NULL
    # field fails closed. The scalar subquery forces one primary-key lookup per entry:
    # join forms let the planner scan every source record once per document (Batch 7).
    conditions.append("""NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(d.manifest) m
        WHERE NOT coalesce((
          SELECT s.status='active'
            AND s.licence IN ('CC0-1.0','CC-BY-SA-4.0')
            AND coalesce(s.permissions->>'display','false')='true'
            AND coalesce(s.permissions->>'cache','false')='true'
            AND coalesce(s.permissions->>'embed','false')='true'
            AND s.place_id IS NOT DISTINCT FROM d.place_id
            AND s.destination_id IS NOT DISTINCT FROM d.destination_id
          FROM source_records s WHERE s.id=CAST(m->>'source_id' AS uuid)
        ), false)
    )""")
    membership = (
        """LEFT JOIN LATERAL (
        SELECT dest.country_code FROM destination_places dp JOIN destinations dest
        ON dest.id=dp.destination_id WHERE dp.place_id=o.id AND dest.status='active'
        AND dp.is_primary AND dp.relationship='within' ORDER BY dest.id LIMIT 1
    ) membership ON true"""
        if place
        else ""
    )
    category = "o.primary_category" if place else "NULL::text"
    coverage = "'cultural_knowledge_only'::text" if place else "o.coverage"
    sql = f"""WITH eligible AS (
        SELECT d.id AS doc_id,o.id AS entity_id,o.name,o.latitude,o.longitude,
          {category} AS category,{country} AS country_code,{coverage} AS coverage,
          wd.external_id AS wikidata_id,d.text,d.manifest,d.content_hash,d.search_vector,
          coalesce((SELECT a.value FROM source_assertions a WHERE a.source_id=wd.id
            AND a.revision=wd.revision AND a.key='aliases'),'[]'::jsonb) AS aliases,
          {distance} AS distance_km
        FROM semantic_documents d JOIN {owner} o ON o.id=d.{owner_key}
        JOIN source_records wd ON wd.{owner_key}=o.id AND wd.provider='wikidata'
        {membership} WHERE {" AND ".join(conditions)}
    ) """
    return sql, params


class SearchService:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        encoder: QueryVectors | None,
        telemetry: Telemetry = DISABLED,
    ):
        self.sessions, self.encoder = sessions, encoder
        self.telemetry = telemetry

    @observed("retrieval.search")
    def search(
        self,
        request: PlaceSearch | DestinationSearch,
        strategy: Literal["hybrid", "lexical_only", "vector_only"] = "hybrid",
        *,
        check: Callable[[], None] | None = None,
    ) -> SearchResponse:
        check = Deadline(3, check).check
        check()
        sql, params = eligible_sql(request)
        warnings = [
            "Bounded source catalogue; visiting conditions and venue availability are unverified."
        ]
        lexical: list[Any] = []
        dense: list[Any] = []
        profile_id = None
        with self.sessions() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            db.execute(text("SET LOCAL lock_timeout = '500ms'"))
            positive_query = db.scalar(
                text("SELECT querytree(websearch_to_tsquery('english',:query))"),
                {"query": request.query},
            )
            check()
            if positive_query in {None, "", "T"}:
                return SearchResponse(
                    kind="place" if isinstance(request, PlaceSearch) else "destination",
                    mode="lexical_only",
                    profile=None,
                    results=[],
                    evidence_tokens=0,
                    warnings=[
                        "A positive searchable term is required; filters were not broadened."
                    ],
                )
            if (
                self.encoder
                and self.encoder.name == PROFILE
                and self.encoder.revision == MODEL_REVISION
            ):
                profile_id = db.scalar(
                    text("""SELECT id FROM embedding_profiles
                    WHERE name=:name AND revision=:revision AND model=:model AND dimension=384
                    AND configuration->>'pooling'='cls' AND configuration->>'normalized'='true'
                    AND configuration->>'query_prefix'=:prefix"""),
                    dict(
                        name=PROFILE, revision=MODEL_REVISION, model=REPOSITORY, prefix=QUERY_PREFIX
                    ),
                )
            vector = None
            if strategy != "lexical_only" and profile_id and self.encoder:
                try:
                    vector = (
                        self.encoder.encode_checked(request.query, check)
                        if isinstance(self.encoder, QueryEncoder)
                        else self.encoder.encode_query(request.query)
                    )
                    check()
                    if not valid_vector(vector):
                        raise ValueError("Invalid query embedding")
                except ExecutionTimeout:
                    raise
                except Exception:
                    warnings.append("Local query encoder unavailable; lexical fallback used.")
                    vector = None
            if vector is None and strategy != "lexical_only":
                warnings.append("Compatible local embeddings unavailable; using lexical_only mode.")
            if strategy != "vector_only" or vector is None:
                check()
                with self.telemetry.span("retrieval.lexical"):
                    lexical = list(
                        db.execute(
                            text(
                                sql
                                + """, scored AS (
                        SELECT e.*, (lower(name)=lower(:query) OR EXISTS (
                            SELECT 1 FROM jsonb_array_elements_text(aliases) alias
                            WHERE lower(alias)=lower(:query))) AS exact,
                            2*ts_rank_cd(to_tsvector('english',name),websearch_to_tsquery('english',:query))
                            +2*ts_rank_cd(to_tsvector('english',aliases::text),
                                websearch_to_tsquery('english',:query))
                            +ts_rank_cd(search_vector,websearch_to_tsquery('english',:query))
                                AS lexical_score
                        FROM eligible e WHERE search_vector @@
                            websearch_to_tsquery('english',:query)
                           OR to_tsvector('english',name) @@ websearch_to_tsquery('english',:query)
                           OR to_tsvector('english',aliases::text) @@
                                websearch_to_tsquery('english',:query)
                           OR lower(name)=lower(:query) OR EXISTS (
                             SELECT 1 FROM jsonb_array_elements_text(aliases) alias
                             WHERE lower(alias)=lower(:query))
                    ), ranked AS (SELECT *,row_number() OVER (
                        PARTITION BY entity_id ORDER BY exact DESC,lexical_score DESC,doc_id)
                        AS rn FROM scored)
                    SELECT * FROM ranked WHERE rn=1
                        ORDER BY exact DESC,lexical_score DESC,entity_id LIMIT 50
                    """
                            ),
                            params,
                        ).mappings()
                    )
            if vector is not None:
                check()
                dense_params = params | {
                    "profile": profile_id,
                    "vector": "[" + ",".join(str(v) for v in vector) + "]",
                }
                with self.telemetry.span("retrieval.vector"):
                    dense = list(
                        db.execute(
                            text(
                                sql
                                + """, scored AS (
                        SELECT e.*,v.vector <=> CAST(:vector AS vector) AS cosine_distance
                        FROM eligible e JOIN document_embeddings v ON v.document_id=e.doc_id
                          AND v.content_hash=e.content_hash AND v.profile_id=:profile
                    ), ranked AS (SELECT *,row_number() OVER (
                        PARTITION BY entity_id ORDER BY cosine_distance,doc_id) AS rn FROM scored)
                    SELECT * FROM ranked WHERE rn=1 ORDER BY cosine_distance,entity_id LIMIT 50
                    """
                            ),
                            dense_params,
                        ).mappings()
                    )
            with self.telemetry.span("retrieval.fusion"):
                # Chunk ranks never accumulate into multiple votes for a single entity.
                scores: dict[uuid.UUID, float] = {}
                rows: dict[uuid.UUID, Any] = {}
                evidence_docs: dict[uuid.UUID, list[Any]] = {}
                exact: set[uuid.UUID] = set()
                for branch in (lexical, dense):
                    check()
                    for rank, row in enumerate(branch, 1):
                        eid = row["entity_id"]
                        scores[eid] = scores.get(eid, 0) + 1 / (60 + rank)
                        rows[eid] = row
                        if row.get("exact"):
                            exact.add(eid)
                        evidence_docs.setdefault(eid, [])
                        if all(d["doc_id"] != row["doc_id"] for d in evidence_docs[eid]):
                            evidence_docs[eid].append(row)
                # Dense-only tails use the floor calibrated on tuning queries.
                dense_distances = {r["entity_id"]: r["cosine_distance"] for r in dense}
                lexical_ids = {r["entity_id"] for r in lexical}
                chosen = [
                    eid
                    for eid in scores
                    if eid in lexical_ids or dense_distances.get(eid, 1) <= 0.36
                ]
                chosen.sort(key=lambda eid: (-scores[eid], eid not in exact, str(eid)))
            with self.telemetry.span("retrieval.evidence"):
                results = []
                used_tokens = 0
                for eid in chosen[: request.limit]:
                    check()
                    evidence = []
                    for doc in evidence_docs[eid][:2]:
                        # UTF-8 bytes conservatively bound tokens without a tokenizer.
                        payload = doc["text"] + json.dumps(doc["manifest"], ensure_ascii=False)
                        try:
                            tokens = (
                                (
                                    self.encoder.count_checked(payload, check)
                                    if isinstance(self.encoder, QueryEncoder)
                                    else self.encoder.token_count(payload)
                                )
                                if self.encoder
                                else len(payload.encode())
                            )
                        except ExecutionTimeout:
                            raise
                        except Exception:
                            tokens = len(payload.encode())
                        if used_tokens + tokens > 6000:
                            continue
                        evidence.append(
                            Evidence(
                                document_id=doc["doc_id"],
                                text=doc["text"],
                                citations=doc["manifest"],
                            )
                        )
                        used_tokens += tokens
                    if not evidence:
                        continue
                    row = rows[eid]
                    results.append(
                        SearchHit(
                            id=eid,
                            wikidata_id=row["wikidata_id"],
                            name=row["name"],
                            category=row["category"],
                            latitude=row["latitude"],
                            longitude=row["longitude"],
                            country_code=row["country_code"],
                            coverage=row["coverage"],
                            score=scores[eid],
                            distance_km=row["distance_km"],
                            evidence=evidence,
                        )
                    )
        mode = "lexical_only" if vector is None else strategy
        check()
        if not results:
            warnings.append(
                "No supported match met the current filters and relevance floor; "
                "filters were not broadened."
            )
        return SearchResponse(
            kind="place" if isinstance(request, PlaceSearch) else "destination",
            mode=mode,
            profile=PROFILE if vector is not None else None,
            results=results,
            warnings=warnings,
            evidence_tokens=used_tokens,
        )
