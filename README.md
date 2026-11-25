# AI Cultural Travel Planner

Source-backed discovery, deterministic planning and local React/Leaflet workspace • 26 October 2026

Discover destinations by cultural interests, find relevant attractions, and build realistic, editable itineraries with sources and explicit uncertainty.

**Status: Phases 1–6 implemented; external APIs remain placeholders.** Open **[the local app](http://localhost:8000/)** or **[saved demo](http://localhost:8000/?demo=1)**. The English React/Leaflet workspace provides cultural discovery, source drawers, 1–5-day London proposals, owned saves/reload and narrow edits with conflict handling. Unknown hours/prices, opt-in estimated walking and source coverage stay visible. Search covers 422 London places and 20 destinations. No live provider integration is claimed. Public deployment has not started; Batch 5 release preparation was tested locally. See [Phase 6 usage, tests and screenshots](docs/PHASE_6.md), [frontend setup](frontend/README.md), [Phase 5 planning](docs/PHASE_5.md), [provider gates](docs/PHASE_4.md) and [query labels for later review](docs/evaluation/PHASE_3_QUERY_REVIEW.md). No commit or push is authorized for the current batch.

## Proposed MVP

**Local-use update (23–24 November 2026):** live Gemini planning works end to end; the server adds real walking legs (ORS), London public transport legs (TfL, key needed) and restaurant suggestions near meal breaks (Geoapify). Tavily is selectable for web search, Turnstile can be disabled for localhost-only development, and two CI failures were fixed. Verification: 506 backend tests, 43 frontend tests, CI browser subset and release image builds. See [Tavily and CI fixes](docs/TAVILY.md).

**Batch 6 preparation (no deployment)** adds legal pages with operator-identity gating, a "Delete my data" control plus an erasure job for saved trips, session/save rate limits, production-hidden API docs, host hardening templates and host/database monitoring with webhook alerts. Verification: 486 backend tests, 43 frontend tests and 7 monitor tests passed. Offsite backups (rclone upload with hash verification, 30-day retention, monitored age, restore drill) were then built and rehearsed locally: a restricted-role backup was pushed, fetched and restored into an empty database with all 37 tables matching. See [Batch 6 preparation](docs/BATCH_6_PREP.md), [Monitoring](docs/MONITORING.md) and [Backups](docs/BACKUPS.md).

**Batch 7 (local readiness)** adds a gated monthly catalogue refresh, fixes a search eligibility query that scanned every source record per document (hybrid p95 521 → 97 ms, identical rankings), restores two deployment templates `.gitignore` had excluded, fixes CI's Ruff steps, and adds release-stack browser journeys for the legal pages and data deletion. Verification: 493 backend tests, 4 HTTPS browser journeys, all retrieval gates. See [Batch 7](docs/BATCH_7.md). Nothing deployed. Nothing was deployed; no commit or push.

The additionally approved **Gemini 2.5 Flash support** is implemented alongside Mistral, selected only by server configuration. All keys remain placeholders and live execution is off; Turnstile and existing spending/security limits remain enforced. Verification: 480 backend tests, 38 frontend tests and four desktop browser checks passed. See [Gemini setup and limits](docs/GEMINI.md). No commit, push or Batch 6 launch.

The additionally approved **Turnstile live-AI guard** is implemented with placeholder keys and existing quotas unchanged. Verification: 448 backend tests, 38 frontend tests and four desktop browser checks passed. See [Turnstile setup and limits](docs/TURNSTILE.md). Live execution remains off; no commit, push or Batch 6 launch.

Audit remediation **Batch 5 is complete locally**: portable HTTPS release images/Compose, restricted DB roles, encrypted backup/restore, secret/dependency checks and CI preparation. Verification: 421 backend tests, 34 frontend tests, two actual HTTPS browser checks, 37-table encrypted restore equivalence and local resource-cap tests passed. See [Batch 5](docs/BATCH_5.md) and the [release runbook](docs/RELEASE_RUNBOOK.md). **Stop before Batch 6.** APIs remain placeholders; no commit, push, cloud provisioning or public launch. Earlier batch boundaries below are historical.

Audit remediation **Batch 4 is complete**: local privacy-safe OpenTelemetry spans/JSON diagnostics, separate reported token usage and conservative limits, and a bounded process-local query-vector cache. Verification: 413 backend tests, 27 packaged feature checks, 34 frontend tests, the actual browser journey and warmed single-client retrieval gates passed; the failed concurrent latency trial is retained. See [Batch 4](docs/BATCH_4.md). **Stop before Batch 5.** APIs remain placeholders; no commit, push, hosted telemetry or cloud provisioning was performed.

Audit remediation **Batch 3 is complete**: enforceable retrieval gates, positive/negative metric separation, MRR/precision, a frozen 56-query benchmark, and parent-prefixed chunks with narrower assertion/citation linkage. Verification: 386 backend tests, 34 frontend tests, the actual browser journey and all real-model benchmark gates passed. See [Batch 3](docs/BATCH_3.md) and the [label review table](docs/evaluation/BATCH_3_QUERY_REVIEW.md). **Stop before Batch 4.** APIs remain placeholders; no commit, push or cloud provisioning was performed by this batch.

Earlier batch handoffs below are historical.

Audit remediation **Batch 2 is complete**: exact mutation permissions, repeated-action stops, persisted approve/reject reviews and tighter cancellation/deadline control. Verification: 354 backend tests, 34 frontend tests and all 16 distinct browser checks passed across the matrix and targeted rerun. [Batch 2 report](docs/BATCH_2.md). Stop before Batch 3; providers remain placeholders and no commit/push is authorized.

Audit remediation **Batch 1 is also complete**: strict request validation, generated model tool schemas, incremental typed results and refreshed frontend contracts. Verification: 324 backend tests and all 16 distinct browser checks passed (one Chrome startup failure passed on targeted rerun). See [Batch 1 details and limitations](docs/BATCH_1.md). Stop before Batch 2; live APIs remain disabled and no cloud deployment is configured.

English interface and discovery; London is the first city with supported itinerary planning. An automatically collected catalogue of approximately 20 European destinations supports destination recommendations with coverage badges. London attractions come from automated, provenance-aware ingestion, never manually entered production POIs.

React + TypeScript + Vite + Tailwind + Leaflet communicate with one FastAPI application. PostgreSQL stores structured data, full-text indexes, pgvector embeddings, conversations, itinerary versions, execution records, and spending reservations. One LangGraph tool-calling agent handles intent and explanations; conventional algorithms handle routing inputs, scheduling and validation. Caddy serves the built frontend and proxies HTTPS API traffic on one Linux VPS through Docker Compose.

No microservices, Redis, separate vector database, autonomous booking, or multi-agent orchestration. An ingestion command uses the backend package and database, scheduled through a host systemd timer. It is not an always-on service.

## Read the plan

| Document | Contents |
| --- | --- |
| [Local location and Git preparation](docs/LOCAL_DEVELOPMENT.md) | Windows folder, local Docker data, environment and Git exclusions |
| [Product requirements](docs/PRODUCT_REQUIREMENTS.md) | Scope, user flows, UX and success criteria |
| [Architecture](docs/ARCHITECTURE.md) | Components, API, persistence and repository layout |
| [Database schema](docs/DATABASE_SCHEMA.md) | Entities, relationships, constraints and indexes |
| [Data ingestion](docs/DATA_INGESTION.md) | Automated discovery, normalization, deduplication and refresh |
| [Sources and licensing](docs/DATA_SOURCES_AND_LICENSING.md) | Researched providers, rights, accounts and decision gates |
| [RAG design](docs/RAG_DESIGN.md) | Embeddings, hybrid retrieval and evaluation |
| [Search setup and results](docs/PHASE_3.md) | Current APIs, filters, benchmark and limits |
| [Agent backend and provider placeholders](docs/PHASE_4.md) | Owned runs, local tools, live gates, demos and verification |
| [Agent and tools](docs/AGENT_AND_TOOLS.md) | Execution flow, typed contracts and tool limits |
| [Itinerary planning](docs/ITINERARY_PLANNING.md) | Scheduling, feasibility and targeted edits |
| [Planning API and results](docs/PHASE_5.md) | Local provisional plans, immutable saves, narrow edits and verification |
| [Frontend/maps and results](docs/PHASE_6.md) | Local UI, responsive map/timeline, offline demo, accessibility and browser verification |
| [Security and cost](docs/SECURITY_AND_COST.md) | Public access controls and atomic accounting |
| [Deployment](docs/DEPLOYMENT.md) | VPS topology, operations and recovery |
| [Roadmap](docs/ROADMAP.md) | Seven phases with tests and acceptance gates |
| [Agent instructions](AGENTS.md) | Rules for incremental implementation |

## Main decisions

- Automatically ingest Wikidata facts first; add permitted Wikipedia excerpts with revision-level attribution. Keep source evidence separate from rendered semantic documents.
- Default to local English BGE small embeddings, 384 dimensions, to avoid embedding API charges. Benchmark CPU latency before release; hosted embeddings remain replaceable.
- Start with exact vector search and PostgreSQL full-text search fused by reciprocal rank. Add an approximate index only after measured need.
- Proposed integrations: Mistral Small for tool calling, Brave for search, Geoapify for supplementary places/hours and restaurants, openrouteservice for walking/driving. All remain conditional on access, rights and smoke tests. Ticket inventory is unsupported by default. TfL basic journey estimates are an optional London integration gate.
- Save itinerary revisions with optimistic concurrency; apply narrow patches and validate the affected day and adjacent legs.
- Anonymous sessions have very small live quotas. A versioned read-only demo remains available with AI and all paid network calls disabled.

## Costs and readiness

Planning envelope: a modest 2-vCPU/4-GB VPS, domain and backup storage, plus an initially capped **USD 10/month variable API budget** and USD 1/day cap. These are operator limits and a sizing hypothesis, not provider quotes. Review real measurements before launch. No API account or infrastructure has been provisioned.

Phases 1–5 provide the backend, ingestion, search, bounded tools and deterministic planning. Phase 6 adds the local user interface; use [frontend setup](frontend/README.md) to build `frontend/dist` before starting the Compose API. `http://localhost:8000/docs` remains available. Live providers are disabled with placeholders. Stop here until explicit Phase 7 approval; no domain, VPS, HTTPS or public release is configured.

Provider research was performed against official sources on 24 October 2026; published documentation is evidence of possible capability, not proof of account access or a working integration. All quoted rates must be checked again when enabling billing.
