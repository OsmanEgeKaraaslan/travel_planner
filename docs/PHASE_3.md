# Phase 3 search implementation and verification

Authorized on 25 October 2026. This document records the Phase 3 search handoff. Subsequent owned-run orchestration and placeholder provider adapters are documented in [Phase 4](PHASE_4.md). Itinerary planning and frontend work have not started.

The user explicitly authorized finishing with assistant-reviewed benchmark labels and reviewing them afterward. The [40-query review table](evaluation/PHASE_3_QUERY_REVIEW.md) is ready for that review. This refines the roadmap's human-label requirement: **these results use assistant judgments, not independent human validation**. Preserve the original dataset/report when correcting labels and create a new version for subsequent evaluation.

## Delivered behavior

- `POST /api/v1/search/places` and `POST /api/v1/search/destinations` have separate strict request contracts, bounded query/response sizes, and source-bearing results. Generated [OpenAPI](evaluation/phase3-openapi.json) records the full contract. API docs are available at `http://localhost:8000/docs` while Compose is running.
- Migration `0003_search` adds a stored English `tsvector` and GIN index. PostgreSQL regenerates the projection on document inserts/updates, including ingestion refreshes. Downgrade/upgrade preserves original evidence. Name and current source aliases receive higher lexical weight; canonical identity always remains the UUID/Wikidata identity.
- Exact pgvector cosine retrieval uses only the pinned BGE small profile, model/revision, 384 dimensions, CLS pooling, normalization, query instruction and matching document hash. Historical vectors and other profiles cannot participate accidentally. Query instruction is added only to queries; existing document vectors remain unchanged.
- Both branches use the same SQL eligibility/filter builder and a repeatable-read snapshot. Active owner, published English document, evidence, valid source ownership, licence and current permissions are required. Quarantined, retired, merged and unpublished records are excluded. Rights withdrawal excludes affected documents even before a rebuild.
- Both branches collapse document hits to entity ranks **before** the top-50 candidate limit. Entity-level reciprocal rank fusion uses `1/(60+rank)` per present branch; UUIDs make ties deterministic. Exact name/alias matches break equal fused scores. Scores are ranking values, not probabilities.
- Results have up to two evidence chunks per entity, including revision links, licences and attribution. Evidence text plus citation metadata is bounded to 6,000 tokens using an untruncated pinned tokenizer. Without the tokenizer, UTF-8 bytes provide a conservative upper bound. The API may return fewer than the requested results when the evidence budget or relevance floor is reached.
- Missing, failed or incompatible local query embeddings produce explicit `lexical_only` mode and a warning. No runtime model download or remote embedding/LLM call occurs. Queries without positive searchable terms return no results. A dense-only candidate must have cosine distance <=0.36; lexical matches remain independently eligible. This is a provisional floor, not a confidence calibration across all possible interests.
- Public search requires the configured same-origin header but does not need an anonymous session/CSRF token because it is read-only. Admission allows 30 requests/minute per direct client and two concurrent searches in one API worker; overload returns 429. Each SQL statement is limited to 1.5 seconds. Client keys are salted HMACs held in a bounded memory map; raw queries/IPs are not logged or stored. Forwarded-IP headers are ignored. Production proxy/NAT behavior needs reassessment before release.

## Filters and coverage

Common filters: ISO alpha-2 country codes, excluded entity UUIDs, Wikidata tag IDs (any requested tag), radius and bounding box. Place requests also accept destination UUID, included categories and excluded categories. Destination requests accept coverage. All supplied constraints combine with AND; list members within an inclusion filter combine with OR. Exclusions take precedence. A contradictory or unknown scope returns an empty result; filters never silently broaden. Negation should be supplied through exclusion fields rather than entrusted to embedding similarity.

Radius applies a conservative bounding region followed by exact spherical haversine distance, including the antimeridian and polar regions. Boxes crossing the antimeridian use `west > east`. Missing coordinates cannot satisfy geographic filters. Place country comes from the active primary `within` destination membership, and place scope uses `within`, never `nearby`. Unknown country values are not inferred: five destination records currently retain `ZZ` from ingestion and will not match their real-country filter until source-backed normalization is improved.

Place coverage is `cultural_knowledge_only`; destination coverage remains `discovery_only`. London is the only populated place scope, but omitting destination scope means the current place catalogue, not an implicit promise to keep future searches in London. Supply `destination_id` when London is required. Coordinates and cultural knowledge do not establish current access, standing structures, a permanent exhibition venue, opening hours, prices or ticket availability. Historical/relocated institutions retain the Phase 2 limitations. No planning badge is inferred by search.

## Reproduce locally

From the project root, with the ignored `.env` prepared as in Phase 1:

```sh
docker compose up -d --wait db
docker compose build api migrate ingest evaluate test
docker compose --profile maintenance run --rm migrate
# Once, if the model volume has not already been populated:
docker compose --profile maintenance run --rm ingest download-model --model-dir /models/bge-small
docker compose up -d --wait api
```

The existing verified model was copied into the Docker model volume for this run; no replacement model or source ingestion was needed. The API mounts it read-only, and its embedding dependencies are pinned in `uv.lock`. Model integrity is checked at startup. A missing model leaves schema readiness healthy and search available in the explicitly degraded lexical mode. `GET /api/v1/capabilities` reports the configured search mode; each result reports its actual mode/profile.

Example requests (send the configured `Origin`, default `http://localhost:8000`):

```sh
curl -X POST http://localhost:8000/api/v1/search/places \
  -H 'Origin: http://localhost:8000' -H 'Content-Type: application/json' \
  -d '{"query":"medicinal plants grown by apothecaries","categories":["park"],"limit":5}'

curl -X POST http://localhost:8000/api/v1/search/destinations \
  -H 'Origin: http://localhost:8000' -H 'Content-Type: application/json' \
  -d '{"query":"Bohemian capital Gothic Renaissance Baroque","limit":5}'
```

Optional host startup uses `uv sync --frozen --all-extras --group dev`, the migrated `DATABASE_URL`, and `SEARCH_MODEL_DIR` pointing to the previously verified model directory. The API never needs the Wikimedia User-Agent; that private value remains in ignored `.env` for ingestion only.

Run the reproducible benchmark and routine tests separately:

```sh
docker compose --profile evaluation run --rm evaluate
docker compose --profile test run --rm test
```

The evaluation profile writes `docs/evaluation/phase3-results-v1.json`. Preserve this original report before rerunning if retaining historical measurements matters. Use the operator CLI's `--report` argument for a different output path. Routine tests use synthetic fixtures/fake query vectors; the benchmark uses the real pinned local model and the unmodified published corpus. No paid API calls are made by either.

## Measured relevance and latency

The fixed [dataset](evaluation/phase3-queries-v1.json) contains 24 place and 16 destination queries, 20 tuning and 20 held-out cases chosen before retrieval measurement. It includes names/aliases, multiple interests, rare subjects, structured exclusions/filters and distinct-but-related identities. Judgments cite saved source revisions; unjudged entities count as zero. The labels are incomplete and often have one direct relevant entity. This is an optimistic small regression benchmark, not proof of general user preference or exhaustive relevance.

The tuning half was measured first. RRF and the provisional relevance floor were retained; the held-out results were then measured without changing labels or ranking to repair the failures.

| Strategy | All 40 Recall@10 | All 40 nDCG@10 | Held-out Recall@10 | Held-out nDCG@10 | Service p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical | 0.525 | 0.543 | 0.500 | 0.535 | 186 ms |
| Vector | 0.925 | 0.930 | 0.900 | 0.935 | 190 ms |
| Hybrid | **0.950** | **0.968** | **0.900** | **0.935** | **371 ms** |

Hybrid exceeds the Recall>=0.85 and nDCG>=0.75 gates. Held-out hybrid nDCG improves over lexical by 0.400, exceeding the required 0.05. Hybrid is retained because it improves the all-query and tuning results over vector-only while preserving held-out performance. No HNSW, reranker, query expansion, query cache or paid model is needed at this scale.

The [actual HTTP smoke](evaluation/phase3-http-smoke.json) exercised all 20 held-out cases through the running API in hybrid mode: p95 **398 ms**, including request parsing and serialization. Search/evaluation containers were capped at **one CPU and 2 GiB**, PostgreSQL at **one CPU and 1 GiB**; together this fits a nominal 2-vCPU/4-GiB envelope with headroom. The benchmark ran under Docker/WSL2, not a purchased VPS. It is single-client, warmed latency, not a concurrent-load SLA. Model verification/load/warm-up took 1.11 seconds; peak evaluation-container memory was about 240 MiB. The [raw report](evaluation/phase3-results-v1.json) records cgroup limits, corpus hash, label hash and every ranking/latency.

The corpus remains 422 active places, 20 destinations, 909 published chunks and 2,176 current/historical vectors. Search/migration did not fetch new source facts or re-embed documents.

Known benchmark misses are preserved: `q02` finds the V&A institution but misses its separately indexed building and includes weak abbreviation tails; `q06` finds Petrie but misses the broadly relevant British Museum; `q38` abstains on the Hanseatic-port query despite relevant Hamburg evidence. Broader lexical recall/abbreviation handling and targeted cultural text enrichment are future options, subject to a new held-out set. No post-hoc label changes were made to hide these misses.

## Verification

Final checks on 25 October 2026:

| Command/check actually run | Result |
| --- | --- |
| `ruff format --check app tests migrations` | Passed; 34 files |
| `ruff check app tests migrations` | Passed |
| `mypy app` | Strict mode passed; 18 application modules |
| `docker compose build api evaluate ingest migrate test` | All five final targets built |
| `docker compose --profile test run --rm test` | **117 passed**, no skips, in 9.72 seconds |
| Migration from empty / `0002_ingestion` → `0003_search` / round trip | Passed against real PostgreSQL/pgvector; evidence preserved; generated index matches metadata |
| `docker compose --profile evaluation run --rm evaluate` | Real-model 40-query benchmark completed; numeric gates passed |
| 20 actual HTTP requests / readiness / capability contract | Passed in hybrid mode; current schema `0003_search` |

Search tests cover both retrieval branches, owner/model/hash isolation, aliases, current licensing/permissions, filters, geometric boundaries, evidence budgets, chunk collapse, weak queries, explicit fallback, API validation and rate/concurrency rejection. Existing Phase 1 ownership/spending and Phase 2 ingestion checks remain in the suite. No SQLite replacement or paid provider was used. The development API/database remain running; the isolated test database is stopped after verification.

The human review table remains available for later corrections, as authorized. This phase produces source excerpts rather than generated answers; subsequent provider/tool behavior is documented in Phase 4. Work stopped before Phase 4 at this historical handoff; current authorization and the Phase 5 boundary are recorded in AGENTS.md.
