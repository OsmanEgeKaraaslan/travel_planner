# Database schema

Current local revision after audit Batch 2: **`0006_execution`**. The additive migration adds `tool_executions.action_key` (nullable for legacy receipts, unique per run), a composite run-owner key and `mutation_reviews`. Reviews hold canonical action arguments, frozen snapshot/diff, action/request hashes, source run, expiry, decision hash and applied result. Owner/FK/check constraints and transactional decisions enforce isolation and exactly-once application of a reviewed decision. No itinerary version is deleted or rewritten. See [Batch 2](BATCH_2.md) for migration-preservation tests, retention limits and actual verification.

The logical target below spans multiple phases. Actual migrations are `0001_foundation`, `0002_ingestion`, `0003_search`, `0004_agent` and `0005_planning`. Phase 5 adds owned `plan_proposals`, `itineraries` and immutable `itinerary_versions`, with an owner composite FK, optimistic revision chain and update-rejecting trigger. The full typed constraints, candidate evidence, snapshot and report are versioned in JSONB; diffs are stored beside the snapshot. There is no conversation/run FK on a trip: owned plans survive short run/checkpoint retention. Proposals expire after 24 hours for use; planning records are retained pending an explicit deletion policy. See [actual Phase 5 contracts and limitations](PHASE_5.md). Earlier source/document/vector history, the search GIN index, owned agent tables and separate `graph_checkpoints` schema are preserved. Tables below describe the target architecture; Phase 5's actual implementation is authoritative where it deliberately simplifies this target.

Logical specification; migrations and SQLAlchemy classes begin in Phase 1. PostgreSQL is the source of truth. Use UUID primary keys, `timestamptz` in UTC for events, destination IANA time zones for schedules, integer minor currency units with ISO currency codes, and explicit checks rather than loosely structured JSON for important filters. JSONB is appropriate for versioned snapshots, source assertions and provider-specific payloads under retention rules.

## Knowledge and provenance

| Entity | Key columns and invariants |
| --- | --- |
| `destinations` | `id`, `name`, `slug` unique, `kind: city|region`, nullable `parent_id` FK, `country_code`, `timezone`, `latitude`, `longitude`, `bbox`, `coverage: discovery_only|planning_supported`, `status`, `updated_at`; latitude [-90,90], longitude [-180,180] |
| `places` | `id`, `name`, `primary_category`, nullable `address`, nullable lat/lon pair, `coordinate_precision`, `status: active|quarantined|retired`, optional `merged_into_id` FK, `updated_at`; published map/planning places require both coordinates |
| `destination_places` | Composite PK `(destination_id,place_id)`, `relationship: within|nearby`, `is_primary`; many-to-many supports overlapping regions, with at most one primary destination per place |
| `tags` | `id`, `kind: period|style|theme|category|landscape|atmosphere`, `slug`, `label`; unique `(kind,slug)` |
| `destination_tags`, `place_tags` | Owner FK + tag FK composite PK, evidence assertion reference; inferred tags must be labeled and reproducibly justified |
| `source_records` | `id`, provider enum, external ID, source revision, canonical URL, source modified time, fetched time, payload hash, licence ID/URL, attribution text, author/history URL, permissions status, next refresh, status; unique `(provider,external_id)` |
| `destination_sources`, `place_sources` | Many-to-many owner/source links, unique pair, role; one source can describe multiple entities |
| `source_assertions` | `id`, `source_record_id` FK, field/claim key, typed value JSONB, evidence pointer/section, source revision, `observed_at`, confidence/review state; assertion belongs to its source, owner resolved through links |
| `semantic_documents` | `id`, exactly one destination/place FK, language, section, text, content hash, generation method/template version, licence/attribution manifest, published flag, created time |
| `document_evidence` | `(document_id,assertion_id)` composite PK; mapping of supported content to assertions, plus optional span offsets |
| `embedding_profiles` | `id`, provider, model name, pinned model revision, dimension, normalization, query prefix, tokenizer revision, active flag; immutable profile configuration |
| `document_embeddings` | `(document_id,profile_id)` PK, document hash, vector, created time; only join embeddings with a matching hash/profile; default physical column `vector(384)` |
| `ingestion_runs` | `id`, scope, configuration hash, stage cursors JSONB, started/ended time, status, counts, error summary; record attempts and published version |
| `ingestion_issues` | `id`, run FK, source FK nullable, entity reference nullable, issue kind, candidate duplicate IDs, evidence, resolution status |

Names and geographic identity are relational; descriptions do not substitute for foreign keys. `source_records` store current normalized snapshots; assertions and document manifests preserve revision identifiers for displayed evidence. Store permitted historical raw payloads in bounded local files keyed by hash only if needed; no permanent HTML archive by default. Removing a source triggers invalidation/rebuild of dependent semantic documents, not untraceable text leftovers.

Changing embedding dimension requires a new typed table/column and migration, not inserting mixed vectors into `vector(384)`. Different model spaces never share a search even when dimensions match. Embedding profile changes build a shadow index and switch only after coverage/evaluation checks; old profile remains rollback-ready temporarily.

## Visiting facts and external caches

| Entity | Columns and rules |
| --- | --- |
| `visiting_facts` | `id`, place FK, field (`hours|admission|closure|duration|official_site`), value JSONB, currency if applicable, evidence state, provider/source FK or permitted URL, observed time, source modified time, valid date range, expiry time; distinguish actual source value from editorial estimate |
| `provider_cache` | `id`, provider, capability, request hash, policy version, permitted response JSONB, evidence links, fetched/expiry time, rights class; unique provider+capability+request hash; cache only when terms permit |
| `official_links` | `id`, place FK, URL, purpose, verification status, source record FK, checked time; initial HTTPS URL and all fetch redirects subject to network policy |

Transient ticket inventory stays in memory or an explicitly allowed short-lived cache (maximum 60 seconds by policy), never knowledge documents. A trip can retain the historical inventory check timestamp and status as a past observation only if provider terms permit; it must expire as a current claim. Zero price is distinct from null. Duration estimates are explicitly `estimated` with a configurable category baseline and uncertainty range; they are not historical facts.

## User and execution state

| Entity | Columns and invariants |
| --- | --- |
| `principals` | `id`, `kind: anonymous|invite`, optional invite identity, created/expiry time, revoked time; no public password system in MVP |
| `sessions` | `id`, principal FK, hash of random bearer cookie, created/last_seen/expires; never store the cookie plaintext |
| `conversations` | `id`, principal FK, destination FK nullable, constraints JSONB + schema version, active itinerary FK nullable, created/updated time |
| `messages` | `id`, conversation FK, monotonic sequence, `role`, bounded content, run FK nullable, created time; unique conversation+sequence |
| `agent_runs` | `id`, principal/conversation FK, status, deadline, start/end time, request hash, reserved amount, model/pricing version, step/call/token counters, result JSONB, error code, lease expiry |
| `tool_calls` | `id`, run FK, unique logical call key, tool name, redacted argument hash, adapter version, status, bounded result reference, latency, provider request ID, actual or conservative cost; uncertain outcomes explicit |
| `run_events` | `(run_id,sequence)` PK, stage, safe payload, created time; SSE replays stage events only |
| `itineraries` | `id`, principal/conversation FK, destination FK, latest revision integer, created/updated time |
| `itinerary_versions` | Composite PK `(itinerary_id,revision)`, base revision, schema version, constraints, snapshot JSONB, validation report, producing run, unique save key, created time; immutable |
| `request_keys` | principal, operation, idempotency key, body hash, run/result reference, expiry; unique principal+operation+key |

Trip snapshots include stable item IDs, date, timezone, start/end instant and local display times, place references, durations, route legs, source references, evidence expiries, locked flags, known cost subtotal and unknown cost count. JSON snapshots keep the schema simple at 30 visits maximum; validate through Pydantic before writes. A later need for analytics can justify normalized day/item tables. Deleted/merged places do not break old trips: retain aliases and the name/evidence snapshot, mark stale and resolve canonical IDs for new edits.

Graph checkpoint tables live in an isolated schema owned by the supported saver, related by authorized run/conversation identifiers. Their lifecycle is included in user deletion and retention jobs.

## Quotas, budgets and coordination

| Entity | Columns and constraints |
| --- | --- |
| `budget_accounts` | `id`, scope (`global_month|global_day|principal_day|provider_day|ingestion_month`), owner/provider reference, period start/end, unit (`usd_micro|credit|request`), cap, spent, reserved; nonnegative integers, unique scope+owner+period+unit |
| `usage_reservations` | `id`, run/batch FK, state, requested/settled amount, pricing version, lease, created/settled time; unique logical reservation key |
| `reservation_allocations` | `(reservation_id,budget_account_id)` PK, amount, settled amount; allows one run to reserve against all applicable limits atomically |
| `usage_ledger` | `id`, reservation FK, unique event key, event type (`reserve|consume|release|adjust`), amount, unit, provider request ID, timestamp; append-only |
| `rate_buckets` | scope+hashed principal/network key+window PK, count, expiry; atomic increments and retention cleanup |
| `runtime_controls` | named live-enabled/kill-switch flags and pricing version, audit timestamps; default disabled on invalid/missing config |

See [Security and cost](SECURITY_AND_COST.md) for transactional accounting. Provider credits and currency are separate units and caps, avoiding conversion of a free daily quota into unlimited requests. No monetary float columns.

## Indexes, integrity and migrations

- B-tree on source provider/external ID; refresh due time; destination links; active place category; owner+updated time; run status/lease; expiry columns. Partial unique primary-destination link.
- GIN on document English weighted `tsvector` (name/aliases highest weight, tags next, body last), with a `simple` alias vector for proper nouns where evaluation warrants it. GIN on structured tag arrays only if arrays replace join tables with a documented migration.
- Latitude/longitude B-tree bounding-box prefilter then deterministic haversine distance. Antimeridian-aware bounds; no PostGIS required for the initial city. Complex polygon/radius workloads may justify PostGIS later.
- Exact cosine search initially; HNSW cosine index on the active embedding partition only after profiling. Index creation and filtered recall behavior must be evaluated against exact results.
- Foreign keys with explicit deletion policies. User deletion cascades owned chats/runs/trips/checkpoints, while shared public knowledge survives. Evidence deletion invalidates documents, never silently strips attribution. `CHECK` exactly one semantic-document owner.
- Migrations create only phase-needed tables: Phase 1 identity, knowledge skeleton and accounting; Phase 2 provenance/documents and baseline embedding profile/storage for ingestion; Phase 3 search indexes and any retrieval-driven embedding changes; Phase 4 conversations/runs/checkpoint setup; Phase 5 trip revisions. Alembic upgrade from empty and previous release is required; destructive rollback uses backup/forward repair rather than claiming every data migration is reversible.

Integration tests use actual PostgreSQL+pgvector, foreign-key violations, filter correctness, concurrent quota admission, session isolation, idempotency and optimistic updates. Backup restore verifies both application and checkpoint schemas.
