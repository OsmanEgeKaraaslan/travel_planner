# Batch 4 — local observability and economical embedding caching

Implemented under explicit Batch 4 approval. Keep APIs as placeholders, do not commit or push, and stop before **Batch 5**. No hosted collector/dashboard, Redis, semantic response cache, provider activation, cloud provisioning or release deployment was added.

## Local tracing and diagnostics

`backend/app/telemetry.py` configures an isolated **OpenTelemetry SDK 1.45.1** provider with a local JSON span exporter. The dependency lock adds only the SDK and its matching semantic-conventions dependency; existing package versions are unchanged. There is no global provider replacement, remote exporter, endpoint, account or subscription. Resource attributes are fixed to the service name; sampling is explicitly configured rather than inherited from environment variables. LangSmith's existing tracing-disabled context remains in place.

Metadata spans cover HTTP handling, agent admission/execution, tools, retrieval encoding/lexical/vector/fusion/evidence stages, model selection, external calls, financial settlement/release, run persistence, planning and mutation reviews. Each span has trace/parent/span IDs and duration. Server-generated request IDs propagate through FastAPI/AnyIO and `copy_context()` into the actual agent executor; run IDs bind worker activity. HTTP spans record fixed route templates, method and status rather than raw paths, query strings or client-supplied trace IDs. HTTP duration ends when response headers are produced, not after a long SSE stream/client transfer.

The exporter has a second attribute allowlist in addition to the instrumentation boundary. Raw queries, prompts, conversations, retrieved text, arbitrary attributes, exception messages/stack traces, cookies, headers, URLs, IPs, owner IDs, credentials and environment values are not exported. Source result QIDs, model/profile/retrieval versions, counts, fixed error codes and pseudonymous request/run IDs are permitted metadata. Those IDs are diagnostic correlation, not a claim of complete anonymization. Unknown error codes become `UNEXPECTED_ERROR`; SDK exception events are disabled. No automatic HTTP/SQL instrumentation is installed.

The normal exporter uses a bounded 256-span queue and exports batches of at most 32 to local stdout/stderr JSON logs. It is best-effort telemetry and may drop spans under overload or process termination. A sink failure does not break trip writes or expose its exception. Financial exposure remains authoritative in the transactional ledger. Uvicorn access logs are disabled in the application's Docker commands to avoid logging raw URLs. Compose caps API log files at 5 MB × 2; this bounds local storage, not a guaranteed 14-day retention policy. Time-based retention, durable collection, production alerts and release setup remain future work.

`backend/app/telemetry_report.py` is a local operator command, not a public endpoint. It summarizes operation counts, inclusive median/p95 timings, errors by fixed code, cache outcomes, known/unknown token usage and settlement metadata. It can filter a run UUID. Input files are bounded to 32 MiB; aggregation retains at most 50,000 spans and ignores malformed/oversized lines without echoing their contents. Missing spans or usage do not count as evidence of zero cost.

The manual instrumentation/exporter implementation follows the [official OpenTelemetry Python instrumentation API](https://opentelemetry.io/docs/languages/python/instrumentation/). No third-party telemetry service is configured.

## Token usage and accounting

`backend/app/model_usage.py` records provider-reported prompt/completion tokens separately from conservative input/output upper bounds. `MistralActions.choose()` preserves its existing typed action and conservative-counter return contract. A valid usage response is recorded even if action parsing later fails; missing/invalid usage remains explicitly unknown. Boolean/string token counts and out-of-bound counts are never accepted as actual usage. `PaidHTTP` distinguishes recorded dispatch exposure from an HTTP attempt, and logs the settlement basis as usage-priced, policy-priced or maximum exposure. These are application charges/exposure, not provider-invoice guarantees.

Owned run results have an additive optional, strict `model_usage` summary: reported token subtotals, reported/unknown/invalid call counts, HTTP/dispatch counts, attempted upper bounds and a completeness flag. A partial subtotal is not a complete total; historical/interrupted results without this data remain null. Local runs with no model calls explicitly have zero reported calls/tokens. Scripted models without usage observations are marked unknown. The public schema and generated frontend types use `evaluation/batch4-openapi.json`; historical snapshots are unchanged.

The existing 24,000 input/6,000 output aggregate conservative limits, model/tool/external call caps, worst-case financial reservations, circuit breakers, cancellation checks and no-uncertain-replay policy are unchanged. Telemetry does not lower a spending charge because a usage field is absent. Provider-reported behavior is tested with synthetic responses only; live-provider compatibility is not claimed. Observations are persisted on completed run results and emitted to local spans; a crash before persistence may leave usage unknown while durable ledger exposure remains protected.

## Bounded query-vector cache

`backend/app/embedding_cache.py` implements a thread-safe process-local exact LRU/TTL cache. Defaults: **256 entries**, **600-second absolute TTL**; configurable limits are 0–1,024 entries and 1–3,600 seconds, with capacity 0 disabling the cache. Vectors use 384 double-precision values (768 KiB for 256 vectors, excluding bounded Python/key metadata). Returning a fresh list prevents callers mutating stored vectors. Nothing is written to PostgreSQL/disk or sent to another service by this cache.

Keys use an ephemeral per-instance HMAC secret over the normalized query plus model/profile/revision/query-instruction/loaded-model identity. Raw query text and cache keys are not logged. Normalization only collapses whitespace, preserving case and punctuation. Model/revision/instruction/reload changes cannot reuse an incompatible key. Namespaces and values are process-local and restart with the model. Conservative sensitive-query heuristics bypass caching for emails, URLs, numeric/address-like input and credential/private-location terms; this is a cache eligibility rule, not comprehensive PII detection or an outbound privacy classifier.

Warm hits check the current cancellation/deadline. Concurrent identical misses recheck after acquiring the existing bounded encoder lock, avoiding duplicate inference. Invalid or late model output is not cached. Expired values are never returned; memory is reclaimed on lookup/insertion or bounded LRU eviction, not a background physical-erasure timer. There is no TTL extension on hits.

**Only query embeddings are cached.** Every retrieval still selects current eligible sources/documents/profile and applies all filters in PostgreSQL. Source-rights withdrawal excludes results even on a warm embedding hit. Results, evidence bundles, provider responses, LLM responses, trip mutations and approvals are not cached. No ownership/consent/accounting check is bypassed. Caching reduces redundant local encoding; it does not promise fewer paid LLM calls.

The reproducible quality benchmark explicitly disables the embedding cache, so a warm cache cannot conceal relevance/latency regressions. Ranking logic, labels, corpus and thresholds remain unchanged from Batch 3.

## Configuration and local operation

`.env.example` documents `TELEMETRY_ENABLED`, `EMBEDDING_CACHE_CAPACITY` and `EMBEDDING_CACHE_TTL_SECONDS`, and Compose forwards them to the API. The private local `.env` remains ignored and is not rewritten. Provider keys stay placeholders, `ALLOW_LIVE=false`, and no actual provider requests are authorized. No database migration is needed; schema remains `0006_execution`.

From the project root, capture logs only to the ignored `.local` directory (raw operational UUIDs belong there):

```powershell
docker compose build api test evaluate
docker compose up -d --no-build --wait api
# backend/: summarize a captured local JSON log slice
.\.venv\Scripts\python.exe -m app.telemetry_report --input ../.local/batch4-api.log
# Add --run <run-uuid> for one diagnostic run.
# Disable cache with EMBEDDING_CACHE_CAPACITY=0; disable spans with TELEMETRY_ENABLED=false.
```

Docker log output may contain non-JSON startup lines; the report ignores them. Avoid committing raw logs. The examples/report contain metadata and aggregates only. New public APIs or a cloud account are not necessary to inspect a run.

## Verification

- Full backend suite with read-only current-source mounts against real disposable PostgreSQL/pgvector: **413 passed, 0 skipped**, 79.62 seconds.
- Focused privacy/provider/cache/search/contract integration selection: **132 passed**, 17.20 seconds.
- Final packaged-image Batch 4 feature checks: **27 passed**, 4.23 seconds.
- Frontend unit/component tests: **34 passed**, 5.92 seconds; TypeScript, API drift, production build and final Prettier checks passed.
- Ruff lint/format and fresh mypy passed; 51 application modules. API/test/evaluation images built.

The initial unit run exposed an observer constructor assumption in a deliberately dependency-free contract fixture (`Tools(None, None)`); the observer now defaults to disabled when the dependency is absent. Assertions were retained. Initial SDK setup used a venv without pip; dependency tooling was instead installed in the ignored workspace and the frozen lock was regenerated. A frontend formatting check flagged the updated schema-check script; Prettier fixed it. No unfinished test failure is counted as a pass.

The first real-model benchmark overlapped app startup and packaged integration tests. Correctness/rankings were unchanged, but three early hybrid cases exceeded one second, so the enforced p95/original-slice latency guards failed. Its [concurrent trial](evaluation/batch4-retrieval-concurrent-trial.json) is preserved. A controlled warmed single-client rerun matching the benchmark's documented scope passed without changing labels, code, resources or thresholds. This is not evidence of a concurrent-load SLA; capacity testing remains Batch 5.

Final verification:

| Check | Result |
| --- | --- |
| Real-model retrieval benchmark versus compatible Batch 3 baseline | **168 retrievals / 56 frozen cases**, all gates passed, cache explicitly disabled |
| Positive held-out hybrid Recall@10 / nDCG@10 / MRR@10 | **0.957 / 0.987 / 1.000** |
| Hybrid retrieval p95 (all cases / held-out) | **397 / 374 ms** |
| Negative abstention; filter/evidence violations | **100%; zero violations**, every strategy |
| Actual browser discovery → proposal → save → preview/reject/approve → reload | **1 passed**, 10.9 seconds |
| Actual cold/warm HTTP searches | Identical hybrid JSON/results; correlated miss/hit spans |
| Encoding duration in those actual requests | **17.138 ms miss / 0.073 ms hit** |
| Captured metadata-only log slice | **107 spans / 39 traces**, including actual worker, persistence, retrieval, planning and review stages |

HTTP header timings in that pair were about 504/354 ms; measured Windows client round trips were 2,712/2,415 ms. These measure different boundaries. The SQL phases also varied, so the total timing difference is not attributed solely to caching. This is a two-request cache smoke, not a load/performance SLA. Final quality timings use the explicitly warmed single-client scope; the failed concurrent trial remains evidence that capacity under concurrent work needs Batch 5 testing.

Evidence: [final retrieval report](evaluation/batch4-retrieval-results.json), [cache smoke](evaluation/batch4-cache-smoke.json), [local telemetry aggregates](evaluation/batch4-telemetry-summary.json), [browser screenshot](evaluation/batch4-review.png), and [sanitized verification](evaluation/batch4-verification.json). Raw operational logs and request IDs stay in ignored `.local` files. New provider spans/token observations are verified with synthetic transports in the isolated test database; production live-run and provider-dispatch counts remain zero. Historical screenshots and Batch 1–3 datasets/reports are preserved.

Actual commands included:

```powershell
# Full suite used read-only current-source/test mounts to avoid redundant dependency builds.
docker compose --profile test run --rm --pull never test pytest -q -p no:cacheprovider tests/test_observability_integration.py tests/test_telemetry.py tests/test_embedding_cache.py tests/test_telemetry_report.py
# Complete frozen quality matrix with caches disabled internally:
docker compose --profile evaluation run --rm --no-deps --pull never evaluate python -m app.search_evaluation --dataset /reports/batch3-queries-v2.json --model-dir /models/bge-small --report /reports/batch4-retrieval-results.json --baseline /reports/batch3-results-v2.json
# frontend/
npm run generate:api
npm run typecheck
npm run test
npm run build
npm run format:check
npm run test:browser -- --grep 'real local discovery' --project=desktop --reporter=list
```

The full 16-case browser matrix was not rerun because the UI behavior is unchanged; all frontend unit/type/build checks and the relevant actual browser journey were rerun. Independent human relevance labels remain pending as documented in Batch 3. No schema migration, source fetch or embedding rebuild was required: **422 places, 20 destinations, 729 published documents and 3,181 current/historical vectors** remain. The local app is left running at `http://localhost:8000/`.


Stop before **Batch 5**. APIs remain placeholders. No commit, push or cloud resource is created by this batch.
