# Phase 2 implementation and verification

Authorized and completed on 24 October 2026. **Phase 2 is complete.** This document records its handoff; subsequent search implementation is documented in [Phase 3](PHASE_3.md). The local catalogue contains 422 published London places across eight categories and 20 destination profiles. The [source-grounded cultural-depth review](PHASE_2_QUALITY_REVIEW.md) passed 27/30 sampled records. Identifiable Wikimedia access works with the operator contact supplied by the user in the ignored local `.env`; neither reports nor persisted run configuration contain that contact.

## Delivered

- Explicit `0002_ingestion` migration adding source records, revisioned assertions, semantic documents, evidence links, typed pgvector storage, pinned embedding profiles, ingestion runs/issues and structured entity tags. The original Phase 1 migration is preserved; upgrade from Phase 1 and from empty are exercised against PostgreSQL.
- Fixed-endpoint, replaceable Wikimedia reader with typed normalized contracts, single-request concurrency, bounded retries, maxlag, Retry-After handling, response/total-byte ceilings and deadlines. A five-second pause follows expensive requests; 401/403 stop immediately. Live clients require an operator contact in their User-Agent before opening a network request.
- Automated European destination discovery and eight London geographic/type groups. No production city descriptions or POI lists are hardcoded. London’s scope identifier, bounding box and taxonomy are configuration. Destination selection requires explicit European-continent assertions rather than assuming every city in a transcontinental country is European.
- Deterministic normalization and source-backed descriptions, aliases, coordinates, categories, styles, periods/themes where present, official website references and revision-level evidence. Template `evidence-v2` preserves source date precision (century, decade, year, month or day) instead of turning placeholder month/day fields into false exact dates. No invented historical details, live hours, prices, inventory, reviews or imagery are embedded.
- Exact source identity deduplication and stable internal IDs; Wikipedia normalization/redirect handling uses page IDs. Shared article identities and significant coordinate changes are quarantined rather than silently merging distinct sites. Spatial/name similarity alone does not justify merging separate Wikidata identities.
- Incremental source hashes and refresh dates, unchanged-vector reuse, per-entity transactions, preserved prior publications on embedding failure, resumable cursors and a cross-process advisory lock. Missing sources require explicit missing-entity responses in two completed refresh attempts before retirement; incomplete discovery never implies deletion.
- Local ONNX BGE small encoder: pinned upstream commit, pinned SHA256 checks for all artifacts, CLS pooling, normalized 384-dimensional vectors and bounded chunks/batches. No hosted embeddings or paid API calls.
- Operator CLI and Docker ingestion profile, separate model/report volumes, publication/count report and deterministic 30-record sample with completed qualitative review. No search routes, ranking, full-text/HNSW indexes or Phase 3 retrieval evaluation were added.

## Run safely

Use a real operator contact that you control and are comfortable sending to Wikimedia. Do not supply an invented contact or impersonate a browser. The [User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy) requires identifiable operator information; the [robot policy](https://wikitech.wikimedia.org/wiki/Robot_policy) and [API usage guidelines](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_API_Usage_Guidelines) govern delays, concurrency and restrictions. Do not retry a policy rejection by rotating agents or endpoints. Authentication or provider assistance may be needed if a correct contact does not resolve access.

From the project root, after preparing `.env` as in Phase 1:

```sh
docker compose up -d --wait db
docker compose build api migrate ingest
docker compose --profile maintenance run --rm migrate
```

Set `WIKIMEDIA_USER_AGENT` in `.env`, for example the product name/version followed by **your actual** contact URL, email or Wikimedia `(project; User:name)` identifier. The supplied development fallback is deliberately insufficient for live requests; the CLI rejects it. No paid API key is needed.

Prepare the pinned local model once (download is about 133 MB plus tokenizer/model-card files):

```sh
docker compose --profile maintenance run --rm ingest download-model --model-dir /models/bge-small
docker compose --profile maintenance run --rm ingest run --per-category 90 --model-dir /models/bge-small --report /reports/latest.json
```

The image prepares writable model/report directories for its non-root user. Download and ingestion are explicit operator actions, never automatic API startup jobs. The report lives in the `ingestion_reports` named volume; a host bind mount can be supplied if you need a user-visible export. Preserve all source notices when sharing excerpts.

Optional host workflow, from `backend/`, with Python 3.12 and uv:

```sh
uv sync --frozen --all-extras --group dev
uv run --env-file ../.env alembic upgrade head
uv run python -m app.ingestion.cli download-model --model-dir .models/bge-small
uv run --env-file ../.env python -m app.ingestion.cli run --per-category 90 --model-dir .models/bge-small --report ingestion-report.json
```

The downloaded model and reports are ignored by Git. Never commit `.env`, session secrets or private operational data. A model download checks its pinned commit and file hashes; runtime does not download missing files implicitly.

## Checkpoints and refresh

On interruption the CLI prints the run UUID and exits 1; source data and cursors remain in PostgreSQL. Resume with identical semantic configuration:

```sh
docker compose --profile maintenance run --rm ingest run --resume RUN_UUID --model-dir /models/bge-small --report /reports/latest.json
```

The operator contact and read-only maxlag tolerance may be corrected on resume without changing data scope. Changes to semantic configuration require a new run. Add `--force-refresh` to recheck existing source revisions; the same flag must be used when resuming that attempt. Without it, fresh records skip network/entity/embedding work. `--wikidata-only` is a separately recorded mode when Wikipedia reuse is disabled; it must not be presented as having the same cultural depth without evaluation.

`--maxlag` defaults to 5 and is bounded to 1..10. The acceptance import used 10 after query-service lag repeatedly deferred the default. This is an explicit read-only tolerance, permitted by the [maxlag documentation](https://www.mediawiki.org/wiki/Manual:Maxlag_parameter); server maxlag/Retry-After responses remain authoritative and defer the job when needed. Authentication/policy rejections are never bypassed.

Two local maintenance commands operate on saved evidence: `revalidate` unpublishes older records that fail the current cultural-depth floor; `rebuild --model-dir PATH --report PATH` regenerates published documents/embeddings after template changes. Rebuild makes no source requests and preserves original source-fetch/next-refresh times. It runs under the ingestion lock and is safe to rerun after interruption; it does not offer `--resume`. Neither command rediscovers coverage.

Defaults are 20 destination candidates, 60 selected candidates per category, at most 2,000 POIs, a 30-minute attempt and a 500-MB total response allowance. The accepted import selected up to 90 candidates per category, ordered by numeric Wikidata ID with a keyset cursor; entity identity remains the full QID. A candidate can match multiple groups, with deterministic category priority. Each decoded response is capped at 8 MB; large full-entity requests are split into five-entity batches, while label requests can contain up to 50 IDs. Broad building/neighborhood type traversal is shallow to bound public query cost; heritage buildings additionally require a heritage-designation assertion. Discovery returns cap/truncation flags and must not be described as exhaustive. Resuming gives the new attempt its own deadline/byte allowance and preserves already processed entities.

Publication now requires at least two non-type cultural source attributes, or a sufficiently substantial excerpt matching at least two cultural evidence families. This rejected many thin archaeological findspots discovered in the first attempt; 344 older thin publications were quarantined while their evidence/history were retained. The heuristic is a floor, not the cultural-quality evaluation: the separate sample review found three remaining weak records. No facts or production POIs were manually supplied to improve the score.

Successful processing exits 0 only if the count gate is met, or 2 if it is not. This exit code does **not** prove the human cultural-quality gate: every report explicitly requires review of its deterministic sample. Invalid CLI configuration can also exit 2. Errors are never turned into fictitious source facts.

## Licensing and publication

Wikidata structured data uses CC0. English Wikipedia’s site metadata was checked and reported CC BY-SA 4.0 (`.../deed.en`). Only that reviewed licence is accepted; other licences stop publication. Excerpts retain page ID/title, revision URL, author-history link, licence, contributor credit and modification notice. Snapshot revision mismatches and disambiguation pages are excluded. Source-fetch times and source-modification times are separate.

Derived Wikipedia excerpts are conservatively treated as CC BY-SA 4.0 content. Notices travel with every semantic document and sample report. Embeddings remain local and are not redistributed; this phase makes no claim that embedding removes source obligations. A consumer must show the retained attribution before exposing this content publicly. No public travel UI currently displays it. OSM database enrichment and Wikimedia Commons media remain disabled.

The implemented schema uses direct optional owner FKs on each canonical source instead of separate source-owner join tables; each source can belong to at most one canonical entity. Ambiguous shared articles are quarantined. Entity tags use one owner-checked relational table. These smaller structures cover this phase without pretending that a building and its collection are always the same entity.

London uses the reviewed `Europe/London` zone. Other cities remain discovery-only and use an internal `Etc/UTC` placeholder until authoritative IANA timezone coverage is added; this placeholder must not be used as a verified local scheduling zone. No city is advertised as supporting itinerary generation in this phase.

## Verification and acceptance

Verified on 24 October 2026; reports and source manifests are in [evaluation/phase2-catalogue.json](evaluation/phase2-catalogue.json) and [evaluation/phase2-runs.json](evaluation/phase2-runs.json).

| Actual check | Result |
| --- | --- |
| `ruff check app tests migrations` / `ruff format --check app tests migrations` | Passed; 27 files |
| `mypy app` | Passed in strict mode; 14 application modules |
| `docker compose build api migrate ingest test` | All four final targets built on the pinned Linux image |
| `docker compose --profile test run --rm test` | **75 passed**, no skips, in 5.49 seconds; real PostgreSQL/pgvector |
| Development migration and readiness | Current schema `0002_ingestion`; Phase 1 identity/accounting retained |
| Expanded live ingestion | Completed run `687b4e58-7c24-4907-bada-6fb89aedc5b7`; 624 tasks, 422 London places and 20 destinations |
| Cultural-depth review | **27/30 (90%)**, threshold 24/30; [individual annotations and limits](PHASE_2_QUALITY_REVIEW.md) |
| Local date-template rebuild | 442 entities; 277 changed vectors and 632 reused; zero source requests; source freshness preserved |
| Empty-database live-snapshot replay | Fresh migrations; all 442 automatically collected source snapshots published; 909 real local-model vectors |
| Unchanged second pass in empty-database replay | 442 unchanged entities; **zero new vectors** |
| Normal incremental ingestion replay | Completed `791d5a54-745d-438e-a847-d06a9d11c35d`; 448 fresh records skipped, zero new publications/vectors, entity/document/vector totals unchanged |
| Paid API usage | **USD 0**; real pinned BGE ONNX model, 384 dimensions, normalized vectors |

Routine tests use original synthetic fixtures, a fake encoder and one captured CC0 scope-entity response. The suite includes all 33 original Phase 1 tests plus source-policy, privacy, integrity, precision and rebuild checks. Real-source ingestion and the real-model empty-database replay are separately reported; they are not counted as routine fixture tests.

The empty-database check replays the complete published live-source snapshot set into an isolated newly migrated PostgreSQL database, then repeats every publication unchanged. It uses the actual local model and original saved source revisions; it does not perform another full external discovery. The generated temporary database was removed after verification. This checks clean-schema reproducibility without repeatedly downloading the same public-source corpus. The normal incremental rerun independently exercises the public discovery path.

The expanded live attempt took 457.59 seconds (70.8 CPU seconds), made 172 bounded source requests and encoded 691 new vectors while reusing previously fresh records. The date-template rebuild took 57.61 seconds without network requests. The final incremental attempt took 254.75 seconds (3.56 CPU seconds), made 86 requests for discovery and rejected candidates, and encoded zero vectors. These are local-machine measurements, not a target-VPS latency or peak-memory benchmark. The full fresh-snapshot replay needed 909 document vectors for 442 entities.

The final integrity audit found zero published documents missing embeddings, evidence or manifests; zero malformed/non-unit embedding vectors; zero invalid active London coordinates; zero duplicate source identities; and zero operator-contact occurrences in persisted run metadata. The incremental replay preserved total database counts: 766 place rows (422 active plus 344 quarantined), 20 destinations and 2,176 historical/current document-vector pairs. Historical versions remain stored; they do not inflate published catalogue counts. The API reports readiness at `0002_ingestion`; only the development API/database remain running, and the isolated test database is stopped.

| Published London category | Count |
| --- | ---: |
| Museum | 86 |
| Church | 80 |
| Park | 66 |
| Monument | 62 |
| Castle | 6 |
| Archaeological site | 12 |
| Historic building | 80 |
| Neighborhood | 30 |

Six discovery categories reached the configured selection bound. **This is not an exhaustive London catalogue.** Historical sites may be demolished, collections may move between venues, and some source names lag article renames. The quality sample identifies these cases. Publication means licensed source-backed knowledge with coordinates, not verified public access or itinerary readiness. No live opening, ticket, price or route claim is made.

Earlier interrupted runs and issue records are retained for diagnosis. They are not represented as successful imports. The original contactless attempt and an early thin-findspot catalogue did not pass acceptance; the current quality floor, expanded numeric discovery and recorded review address those failures.

The operator email appears only in ignored local configuration and Wikimedia request headers. Model downloads use a separate generic application identifier. Run configuration replaces the User-Agent with `configured-at-runtime`; source documents, exports and reports do not retain it. Git has no automatic commit. Work stops at the Phase 2 boundary; no Phase 3 retrieval API or evaluation was implemented.
