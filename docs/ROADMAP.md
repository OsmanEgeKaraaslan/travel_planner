# Phased development roadmap

**Batch 7 (local readiness) is complete**: gated catalogue refresh, search latency root cause fixed, CI fixes and HTTPS release journeys. See [Batch 7](BATCH_7.md). **Stop before Batch 8** (real-model gates, which need provider keys). Nothing deployed.

The additionally approved **Gemini 2.5 Flash support** is implemented alongside Mistral, selected only by server configuration. All keys remain placeholders and live execution is off; Turnstile and existing spending/security limits remain enforced. Verification: 480 backend tests, 38 frontend tests and four desktop browser checks passed. See [Gemini setup and limits](GEMINI.md). No commit, push or Batch 6 launch.

The additionally approved **Turnstile live-AI guard** is implemented with placeholder keys and existing quotas unchanged. Verification: 448 backend tests, 38 frontend tests and four desktop browser checks passed. See [Turnstile setup and limits](TURNSTILE.md). Live execution remains off; no commit, push or Batch 6 launch.

Audit remediation **Batch 5 is complete locally**: portable HTTPS release images/Compose, restricted DB roles, encrypted backup/restore, secret/dependency checks and CI preparation. Verification: 421 backend tests, 34 frontend tests, two actual HTTPS browser checks, 37-table encrypted restore equivalence and local resource-cap tests passed. See [Batch 5](BATCH_5.md) and the [release runbook](RELEASE_RUNBOOK.md). **Stop before Batch 6.** APIs remain placeholders; no commit, push, cloud provisioning or public launch. Earlier batch boundaries below are historical.


Phase 0 documentation and Phases 1–6 are delivered in their documented modes. The user approved Phase 6 while retaining placeholder APIs and the prohibition on commits/pushes. The local React/Leaflet app now uses the tested search/planning/revision backend and static API-independent demo. Verification: 279 backend tests, 27 frontend unit tests and 16 browser checks passed; four viewport-duplicate browser cases are intentionally skipped. The local schema remains `0005_planning`; no UI migration is needed. See [Phase 6 evidence and limits](PHASE_6.md), [Phase 5](PHASE_5.md), [provider gates](PHASE_4.md) and [labels for later review](evaluation/PHASE_3_QUERY_REVIEW.md). The 422 London places and 20 destinations remain intact. Phase 7 has not started. Do not commit or push without subsequent user authorization.

The requested order is retained. Small refinements: identity and spending invariants start in Phase 1; minimal quotas/security must work before any live AI in Phase 4; the free demo is prepared alongside backend scenarios, then integrated in Phase 6. Phase 7 is release hardening, not the first security implementation. Intermediate phases are testable through APIs/CLI before the UI exists.

## Phase 1 — Backend and database foundation

**Objective:** reproducible local backend/DB foundation with secure anonymous ownership and durable accounting primitives, without production data or live AI.

**Dependencies:** explicit Phase 1 approval; Phase 0 architectural decisions. Docker availability and dependency installation must be checked rather than assumed.

**Deliverables/tasks:** initialize project Git only if appropriate, backend package with locked dependencies, configuration and placeholder environment template, FastAPI lifespan/health/error contracts, Compose development PostgreSQL+pgvector, SQLAlchemy sessions, initial Alembic migration, destination/place/identity/budget skeleton tables, session issuance/revocation and owner-scoped minimal resource, accounting service with reservation/consume/release semantics and fake dispatch boundary. Add pytest/real PostgreSQL harness, formatting/type checks and clear local setup instructions. Keep ledger sufficiently small and concrete; do not build billing UI or generic payments infrastructure.

**Tests:** health/readiness failure paths; migration from empty; FK/check constraints and vector extension smoke; session expiry and owner isolation; parallel quota reservations and idempotent accounting, uncertain-call conservative settlement, period rollover. Synthetic fixtures only; no live external calls. Confirm tests against PostgreSQL rather than SQLite.

**Acceptance:** a new developer can start DB/API following README, migrate from empty and obtain readiness; revoked/unowned resources are inaccessible; 20 concurrent reservation attempts against a small cap never exceed it; duplicate reserve/settle produces one accounting event; no required real API keys and no application code outside Phase 1 scope. Record actual commands and results.

**Risks:** Windows Docker setup, extension/driver compatibility, database race conditions. Address with Linux Compose test target and small focused concurrency tests.

## Phase 2 — Automated data ingestion

**Objective:** reproducibly populate useful London cultural knowledge and a small destination catalogue.

**Dependencies:** Phase 1; Wikimedia access/text-rights gate. OSM is optional and remains disabled without its own rights gate.

**Deliverables/tasks:** provenance/assertion/document schema; source adapters and fixture recordings; automated destination/POI discovery; normalization/category mapping; conservative identity resolution; semantic templates; incremental cursors/hashes/refresh; source/attribution manifests; issue report and operator ingestion CLI. Add local embedding batch stage/profile metadata only as needed to complete ingestion; retrieval tuning belongs to Phase 3. Document scope query and limits. No production manual POI list.

**Tests:** source contracts, replay/resume, duplicate links/close distinct venues, missing fields, 429/maxlag/backoff, revision changes, licence failure, incomplete-run deletion prevention and embedding failure. One separately labeled bounded real-source smoke test.

**Acceptance:** from empty DB, automatically publish >=150 London POIs across >=5 categories and >=15 destination profiles with permitted text, valid coordinates and complete provenance. At least 80% of a deterministic 30-place sample has two supported cultural attributes beyond name/location/category. Unchanged rerun adds no duplicate entities or unnecessary embeddings. Changed source refreshes only affected documents. Missing quality gate is reported, never filled with fabricated/manual production facts.

**Risks:** narrow queries missing sites, weak cultural text, Wikimedia service limits, identity and licence ambiguity. Preserve blocked records and quantify gaps; narrow declared coverage if required.

## Phase 3 — RAG and semantic search

**Status:** complete under the user's approved later label-review workflow. Measured all-query Recall@10 0.950, nDCG@10 0.968; held-out values 0.900 and 0.935. Actual HTTP p95 398 ms in the documented local resource envelope. See [verification and limitations](PHASE_3.md). Labels are assistant-reviewed, not independently human-validated; do not misrepresent that distinction.

**Objective:** meaningful API-based interest discovery without relying on an LLM.

**Dependencies:** Phase 2 published evidence and embeddings; local-model resource benchmark.

**Deliverables/tasks:** pinned embedding profile/query encoder, typed destination/place search routes, full-text indexes, exact cosine retrieval, entity-level RRF, structured/geo/exclusion filters, aliases and citation-bearing result schemas. Build human-labeled held-out query set and baseline report. Only add HNSW if measurement requires it.

**Tests:** PostgreSQL filter correctness, model/hash isolation, null coordinates, alias matches, no duplicate entities, empty/weak results and lexical-only fallback; relevance evaluation and VPS-like latency benchmark.

**Acceptance:** all metadata/geo filters pass; Recall@10 >=0.85 and nDCG@10 >=0.75 on versioned 40-query set; hybrid beats lexical nDCG by >=0.05 or a documented measured choice favors simpler retrieval. Search p95 <1 s on target-scale data/hardware. Results carry usable evidence/coverage; zero live model calls required for search. If measured targets fail, document remediation before claiming phase acceptance.

**Risks:** shallow descriptions, subjective destination labels, English model recall. Improve evidence/taxonomy first, then consider costed reranking.

## Phase 4 — Agent orchestration and external tools

**Status:** implemented in the explicitly requested placeholder mode. One bounded graph, owned persistence, tool/provider adapters, durable quota/accounting, SSE/poll/cancel and static demos are present. Missing credentials leave all external adapters unsupported. Real credentialed smoke tests are pending and must precede live activation; mock tests are labeled synthetic. See [actual verification](PHASE_4.md). Phase 5 subsequently added local planning/load/save tools without enabling any external API.

**Objective:** one bounded agent that selectively retrieves and checks information with honest failure behavior.

**Dependencies:** Phase 3; LLM/search/places access, pricing, retention and privacy gates. Directions adapter can be added here for Phase 5, but live use needs its quota gate. Ticket inventory and TfL are optional, never blocking default official-link behavior.

**Deliverables/tasks:** conversation/message/run/checkpoint persistence; typed registry and shared envelopes; model adapter; search, details, visiting-info, ticket-link, restaurant and route adapters; SSE/polling/cancel; atomic budget admission wired around every paid boundary; per-principal/network quotas, bounded concurrency/deadlines, capability flags and kill switch. Start a small permitted backend demo artifact set with no live execution path. Planner tool is registered as unsupported until Phase 5 rather than faked as functioning.

**Tests:** scripted tool selection, schema errors, injected page instructions, missing/contradictory hours, unknown inventory, provider timeout/429, no storage rights, replay/ownership, restart interruption, strict step/token/deadline limits and no provider calls on admission denial. Credentialed smoke tests run separately inside the ledger.

**Acceptance:** simple destination discovery avoids routing/ticket checks; missing inventory always returns unknown plus official link if available; all billable calls are reserved/accounted; same request key never starts another run; cancel/restart preserves conservative exposure; cross-session graph access denied. Demonstrate one real selected-provider interaction per enabled adapter and label adapters without credentials `unsupported`. Never count mocked integrations as live.

**Risks:** model schema reliability, provider account barriers, query retention/storage limitations and stale visiting facts. Disable individual adapters without breaking local discovery.

## Phase 5 — Itinerary planning and validation

**Status:** complete for the approved local/placeholder scope. Thirty named synthetic boundary fixtures and 60 seeded randomized property cases pass; the full backend suite has 277 passes. Immutable PostgreSQL revisions, owner isolation, optimistic 409 conflicts, narrow replace/reorder/remove/lock, source manifests and exact unrelated-day preservation are verified. The 30-candidate/five-day benchmark returned a valid bounded proposal in <=4.007 seconds, retaining 23 visits at the four-second search cutoff. Actual local HTTP retrieval → proposal → save → edit → historical/latest reload passed. Real-catalogue proposals remain provisional because provider facts are unknown and walking is estimated only with consent. No live provider or frontend is claimed. [Details, deliberate simplifications and retention/provider gates](PHASE_5.md).

**Objective:** realistic, explainable 1–5-day London plans and narrow edits with preserved unrelated state.

**Dependencies:** Phase 4; route capability gate or explicit estimated-walking fallback, visiting fact normalization, owned trip revision persistence.

**Deliverables/tasks:** constraint/snapshot/diff/report types; opening-window and duration normalization; bounded insertion/local improvement; route/time/walk/cost validation; immutable version save/load; targeted replace/reorder operations and conflict handling; fully sourced demo planning/edit scenarios. No purchases, multi-city optimization or learned preferences.

**Tests:** 30 independently validated fixtures plus property tests for no overlaps; holiday/overnight/DST intervals, last-entry, unknown price/hours, unreachable and asymmetric routes, meal windows, global budget, locked visits, concurrent edits and exact preservation of unrelated days.

**Acceptance:** zero known hard constraint violations in accepted fixture plans; unknown facts force provisional/clarification as specified; no fabricated route geometry/inventory; narrow edit retains unaffected item IDs and normalized fields; optimistic conflicts return 409; planner <=5 s under bounded candidates. A complete backend vertical slice can retrieve, plan, revise, reload and explain its assumptions.

**Risks:** travel matrix costs, incomplete holiday data and heuristic solution quality. Respect caps and return fewer/provisional items instead of inventing certainty.

## Phase 6 — Frontend and maps

**Status:** complete for the approved local/placeholder scope. English React/Vite/TypeScript/Tailwind/Leaflet workspace, generated/drift-checked API types, owned conversation progress/cancel, source cards/drawers, constraints form, map/timeline selection, save/reload, narrow edits/diffs, 409 handling and mobile tabs are implemented. Static demo/filter/recorded edits work with API traffic blocked. Responsive/keyboard/reduced-motion/contrast/target-size checks, visible attribution and estimated connector styling are verified. Local app: `http://localhost:8000/`. No live-provider or full independent accessibility certification is claimed. [Actual checks and remaining release gates](PHASE_6.md).

**Objective:** polished public-facing interaction over the verified backend slice.

**Dependencies:** Phase 5 contracts; selected tile service policy/attribution; versioned demo artifacts.

**Deliverables/tasks:** React/Vite/TypeScript/Tailwind setup, generated API types, chat and progress/cancel, recommendation cards, source detail drawer, date/preferences form, synchronized map/timeline and responsive mobile tabs. Implement loading, empty, partial, offline, version-conflict, quota and capability states. Demo mode uses only static pre-generated scenarios; permit basic local navigation and documented edit-example playback.

**Tests:** Vitest/Testing Library for components and state, TS typecheck/build, browser smoke covering discovery → plan → edit → reload; keyboard/focus and responsive visual checks; server down/invalid credentials/provider denied/demo scenario checks. Tile attribution and estimated-route styling are inspected at mobile sizes.

**Acceptance:** map and list/timeline share stable IDs; sources/evidence/coverage are visible; unverified ticket state cannot be confused with available; replacement diff and conflicts preserve old plan; demo works with all billable network calls blocked and with API down. Keyboard-accessible list alternative covers every map task; targeted WCAG 2.2 AA review records outstanding issues.

**Risks:** UX density, stale client state, misleading loading/evidence labels and mobile map usability. Prefer focused panels and authoritative server revision IDs.

## Phase 7 — Security, evaluation and deployment

**Objective:** safely release the measured end-to-end application to one VPS.

**Dependencies:** Phase 6; domain/VPS/backup accounts, current provider rights/prices, release checklist evidence.

**Deliverables/tasks:** production Docker/Caddy configuration, locked images, HTTPS, non-root/runtime DB roles, security headers, CI, secret scanning, dependency review, bounded load tests, evaluation reports, usage/latency logs, tested budget alerts/kill switch, timers, retention/deletion, off-host backups and restore/runbook. Final factuality/relevance/feasibility review, provider capability matrix and documented limitations. Deploy with live AI initially disabled, then explicitly enable passed capabilities within caps.

**Tests:** full relevant backend/frontend suites, actual PostgreSQL migrations and concurrent accounting, adversarial prompt-injection/SSRF/ownership, quota abuse, 10 concurrent submissions with only 2 admitted active runs, soak for leaks, network-off demo, HTTPS/SSE/restart, backup restore and deletion retention. Run modest live smoke tests after approval for this phase, within the existing API budget.

**Acceptance:** no unresolved high-severity security issues; zero invented inventory claims in 20 adversarial/failure conversations; citation entailment >=0.95 on 30 sampled answers; retrieval targets retained; p95 complete plan <60 s where providers respond normally with enforced 90 s deadline; no unaccounted paid calls in failure/concurrency tests. Demo survives paid-service outage and API unavailability. Restored data meets <=24 h RPO and measured <=4 h RTO. Current sources/rights/keys are documented for every enabled capability; all operating limits are visible to operator.

**Risks:** small-host memory, provider variability, stale external policies and backup failure. Accept public live traffic only after measured gates; reduce scope/concurrency rather than add infrastructure preemptively.

## Cross-phase definition of done

Record scope, changed files, actual verification commands/results, migration implications, known limitations and unresolved provider gates. Keep earlier accepted behavior working. CI must be free of paid external calls. Do not mark numerical targets achieved merely because tests were written. A failed acceptance gate requires correction or an explicit documented scope decision before claiming completion.

## Next authorized step

Audit remediation **Batch 4 is complete**: local privacy-safe OpenTelemetry spans/JSON diagnostics, separate reported token usage and conservative limits, and a bounded process-local query-vector cache. Verification: 413 backend tests, 27 packaged feature checks, 34 frontend tests, the actual browser journey and warmed single-client retrieval gates passed; the failed concurrent latency trial is retained. See [Batch 4](BATCH_4.md). **Stop before Batch 5.** APIs remain placeholders; no commit, push, hosted telemetry or cloud provisioning was performed.

Audit remediation **Batch 3 is complete**: enforceable retrieval gates, positive/negative metric separation, MRR/precision, a frozen 56-query benchmark, and parent-prefixed chunks with narrower assertion/citation linkage. Verification: 386 backend tests, 34 frontend tests, the actual browser journey and all real-model benchmark gates passed. See [Batch 3](BATCH_3.md) and the [label review table](evaluation/BATCH_3_QUERY_REVIEW.md). **Stop before Batch 4.** APIs remain placeholders; no commit, push or cloud provisioning was performed by this batch.

Earlier batch authorization boundaries below are historical.

Audit remediation **Batch 2 is complete** under the user's explicit approval: exact mutation scope, persisted reviews, repeated-action termination and deadline/cancellation controls. Local schema is `0006_execution`; 354 backend tests, 34 frontend tests and all 16 distinct browser checks passed across the matrix and focused rerun. See [Batch 2](BATCH_2.md). **Stop before Batch 3.** Cloud provisioning, live-provider activation, commits and pushes remain unauthorized. The earlier scope notes below are historical.

Audit remediation Batch 1 was explicitly approved on 29 October 2026. Its contract changes and verification status are recorded in [Batch 1](BATCH_1.md). Stop before Batch 2; no cloud provisioning, provider activation, commit or push is authorized by this batch. The earlier phase evidence below remains historical.

Batch 1 is now complete: 324 real-PostgreSQL backend tests passed, with all 16 distinct browser checks passing across the matrix and one targeted launch rerun. The local app runs with placeholder providers; the storage blocker is resolved. The next remediation batch remains unapproved.

Stop here: Phase 6 is implemented and verified; Phase 7 public deployment/release hardening requires explicit approval. Keep external APIs as placeholders, `ALLOW_LIVE=false`, and the operator kill switch off. Provider activation requires credentials, reviewed rights/privacy/pricing/storage policies and bounded real smoke tests. Do not commit or push without user authorization.
