# Batch 3 — retrieval quality gates and contextual evidence

Authorized scope: enforce retrieval quality thresholds, separate negative-query abstention from positive-query relevance, add MRR/precision and negative/ambiguous cases, and improve chunk context/evidence linkage. APIs remain placeholders, live execution is disabled, and work stops before Batch 4. No commits, pushes, cloud resources, or paid calls are part of this batch.

## Implementation

- `backend/app/retrieval_quality.py` owns versioned metric semantics, dataset validation, summaries and deterministic gates. Positive queries report Recall@10, graded nDCG@10, MRR@10, Hit Rate@10, precision@10 and precision among returned results. Negative queries have null positive-query metrics and a separate abstention-accuracy score. A correct empty response cannot inflate recall or nDCG.
- `backend/app/search_evaluation.py` runs lexical, exact-vector and hybrid retrieval independently of generation. Reports include dataset/model/retrieval versions, hashes, per-case rankings, evidence budgets, measured service latency, slice summaries, corpus counts and gates. The corpus fingerprint includes permissions, source assertions, manifests, active owner/filter metadata, memberships, tags, vectors and model configuration. A corpus change during a run invalidates measurement.
- `backend/app/retrieval_audit.py` independently checks returned metadata, category/country/exclusion/destination/tag/geographic filters, duplicate entities and stored evidence ownership, text/hash, parent identity, assertion-to-citation revision links and current source rights. It does not call an LLM judge. Audit database work runs after retrieval timing, so reported latency is the retrieval service latency, not the operator audit duration.
- The CLI writes reports and exits **0** only when gates pass, **2** on a completed evaluation that fails gates, and nonzero on execution/configuration errors. `--check-report` recalculates metrics from stored rankings without a database/model; stored aggregate scores cannot override the gates. Partial splits can be inspected but cannot pass the full release gate. An optional compatible `--baseline` rejects corpus/model/dataset/retrieval mismatches and more than 0.02 held-out recall/nDCG/MRR regression.
- Compose's evaluation command now targets `batch3-queries-v2.json` and `batch3-results-v2.json`, preserving historical Phase 3 artifacts. Gate/CLI tests run in the normal backend suite without credentials or a model download. GitHub CI/release infrastructure remains Batch 5 work; no hosted workflow or cloud resource was added here.

## Enforced gates

For both all-query and held-out scopes: positive Recall@10 >=0.85, positive nDCG@10 >=0.75, hybrid nDCG improvement over fresh lexical results >=0.05, negative abstention accuracy 100%, and warmed retrieval p95 <1,000 ms. At least 40 positive and six negative cases overall, and 20 positive and three negative held-out cases are required. Every strategy must have zero filter/evidence violations and zero unexpected embedding fallbacks.

The complete 40-query original positive slice is mandatory. Its historical Recall@10 0.950 and rounded nDCG@10 0.968 define additional floors of 0.930 and 0.948 (a 0.02 allowance), with p95 below one second. Added easy cases cannot conceal degradation on the original cases. Missing/duplicate rows, duplicate/invalid ranked entities, non-finite latency, invalid counters, missing identities or dataset hash mismatch fail closed. Source/corpus changes require deliberate remeasurement rather than silently treating incompatible baselines as comparable.

## Frozen evaluation data and review

[Version 2](evaluation/batch3-queries-v2.json) contains **56 cases: 46 positive and 10 negative**, split into 28 tuning and 28 held-out cases; each split has 23 positive/five negative cases. All original 40 queries, splits, grades, rationales and saved source references are unchanged. Six ambiguous-name/identity cases and ten negative cases were added before retrieval measurement. Negatives cover contradictory and empty country/category/geographic scopes, no-positive-term input and unsupported nonsense. Natural-language negation understanding is not claimed.

The [source-linked review table](evaluation/BATCH_3_QUERY_REVIEW.md) is ready for later user corrections, as previously authorized. Labels remain **assistant-reviewed; independent human review is pending**. Judgments are incomplete. Precision treats unjudged entities as nonrelevant and is a diagnostic lower bound, not an exhaustively judged production quality score. Correct labels by producing a new dataset/report version, never rewriting the measured version.

These cases were inspected repeatedly during chunk-size diagnosis. The held-out label split remains frozen, but it is no longer an untouched independent experiment. An unseen, human-reviewed set is still needed before making broad quality claims. No generated-answer faithfulness or sentence entailment score is claimed.

## Chunk context and evidence

`backend/app/ingestion/chunking.py` builds sentence-oriented chunks with the exact sourced parent name on every chunk. It reserves parent context within a **160-token** total budget using the pinned, untruncated local tokenizer; an encoder without token counting uses conservative UTF-8 bytes. Oversized sentences use exact word excerpts under the same budget; oversized names/tokens are rejected rather than silently truncated. Existing modification notices identify shortened/chunked Wikipedia excerpts. `LocalBGE` now checks the untruncated token count before inference.

`document_parts()` records which source assertion rendered each stable text component. Publication links only those assertions, plus the sourced parent-name assertion, to each chunk and filters its citation manifest accordingly. Coordinates, websites, unrelated attributes and unrelated source revisions are not automatically linked to every chunk. Search excludes a chunk whose evidence links refer to a foreign owner or a revision absent from its manifest. Rebuild and quality exports union the owner’s chunk manifests so splitting citation sets cannot drop a source on a later rebuild.

This is assertion-level provenance and parent-name context. Wikipedia excerpts remain one stored source assertion that may support multiple chunks; sentence-level source offsets, parent-document expansion and independent factual entailment remain future work. RRF, exact filtered vector search and the existing dense-distance floor are retained. No reranker, query-expansion API, caching or telemetry service was introduced.

## Local data safety and measured tuning

A private Git-ignored `pg_dump -Fc` backup was created before rebuilding; `pg_restore --list` validated its archive directory. This is not a full restore drill. Local publications were rebuilt only from stored permitted source revisions and existing local model files, without Wikimedia/API requests or fresh facts. Each rebuild was followed by an idempotence check. Source freshness and all itinerary/version rows were fingerprinted before and after and remained unchanged.

The initial 300-token contextual chunks passed broad thresholds but lost original matches on q20 and q39, while recovering q38. The preserved [trial report](evaluation/batch3-results-context300-trial.json) fails the added original-slice regression guard. The final 160-token chunks recovered those losses. Labels, the 0.36 dense-distance floor, and numerical relevance targets were not relaxed to obtain a pass. Original-query scores and the expanded score must not be presented as directly comparable averages.

No database migration or public response contract change was needed; schema remains **`0006_execution`**, and the saved Batch 2 OpenAPI/frontend types remain current. Old documents/vectors are retained as historical records; they are excluded from retrieval when unpublished. Existing trip versions are not rewritten. Old pending reviews/proposals may need fresh preparation if their catalogue manifest is stale, as required by existing validation.

## Verification

Final checks on 29 October 2026:

| Check | Actual result |
| --- | --- |
| Full backend suite from final built image; real isolated PostgreSQL/pgvector | **386 passed, 0 skipped**, 70.21 seconds |
| Focused local metrics/gate/chunk unit checks | **25 passed**, 5.72 seconds |
| Frontend unit/component checks | **34 passed**, 6.63 seconds |
| Frontend TypeScript and saved API-schema drift | Passed; public Batch 2 schema remains current |
| Backend Ruff lint/format and fresh mypy | Passed; 47 application modules |
| API/test/evaluation image builds | Passed |
| Final real-model benchmark | **56 cases × 3 strategies = 168 measured retrievals; all gates passed** |
| Final actual Chrome discovery → proposal → save → preview → reject → approve → reload | **1 passed**, 13.5 seconds |
| Offline saved-report/baseline check | Exit **0** |
| Deliberately regressed rankings retaining stale high aggregate scores | Exit **2**; relevance and original-slice guards failed |

| Strategy/scope | Positive Recall@10 | Positive nDCG@10 | MRR@10 | Negative abstention | Retrieval p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Held-out lexical | 0.565 | 0.596 | 0.609 | 100% | 255 ms |
| Held-out vector | 0.935 | 0.970 | 1.000 | 100% | 388 ms |
| Held-out hybrid | 0.957 | 0.987 | 1.000 | 100% | 541 ms |
| All hybrid | 0.957 | 0.972 | 0.978 | 100% | 584 ms |
| Original 40 hybrid | 0.950 | 0.968 | 0.975 | n/a | 584 ms |

Every strategy recorded zero filter/evidence violations and no unexpected fallback. Final catalogue: **422 active places, 20 destinations, 729 published contextual chunks, 3,181 current/historical embeddings**. Historical documents/vectors remain stored. The evaluation container is limited to one CPU and 2 GiB; PostgreSQL to one CPU and 1 GiB. Measurements are warmed local Docker/WSL service timings, not an HTTP/load-test SLA or a purchased-host guarantee. The final browser smoke overlapped the start of the evaluation; the final p95 is the recorded result, not the lower earlier diagnostic timing.

The [raw final benchmark](evaluation/batch3-results-v2.json), [rebuild verification](evaluation/batch3-rebuild.json), [sanitized verification](evaluation/batch3-verification.json) and [browser review screenshot](evaluation/batch3-review.png) preserve the evidence. The 16-case browser matrix from Batch 2 was not rerun because the UI contract did not change; this batch reran the relevant actual discovery/planning/review journey and all frontend unit/type checks.

An initial local test attempt could not use the sandbox temporary directory; an explicit ignored workspace temp directory resolved it. An intermediate source-mounted full run had one CLI test failure because its subprocess saw a new gate while the parent process still held the previous fixture definition. No test/assertion was removed. Final verification uses an immutable built image, and all 386 tests pass. The original-slice regression guard also caught the broad-chunk quality problem before completion; its failed trial is preserved above.

Reproduction from the project root (ignored local environment and existing local model required):

```powershell
docker compose build api test evaluate
docker compose --profile test run --rm --pull never test pytest -q -p no:cacheprovider
docker compose --profile evaluation run --rm --no-deps --pull never evaluate
docker compose up -d --no-build --wait api
# backend/: recheck saved rankings without database access or provider calls
.\.venv\Scripts\python.exe -m app.search_evaluation --dataset ../docs/evaluation/batch3-queries-v2.json --check-report ../docs/evaluation/batch3-results-v2.json --report ../.local/batch3-report-check.json
```

The evaluation command requires the rebuilt local corpus. A fresh empty database is expected to fail; do not fabricate catalogue fixtures to pass the real-model benchmark. Routine synthetic tests remain isolated in a database ending `_test`.

The local app is `http://localhost:8000/`. APIs remain placeholders. Stop before **Batch 4**; no commit or push.
