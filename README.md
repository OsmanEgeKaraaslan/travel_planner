# AI Cultural Travel Planner

Source-backed discovery, deterministic planning and local React/Leaflet workspace • 26 October 2026

Discover destinations by cultural interests, find relevant attractions, and build realistic, editable itineraries with sources and explicit uncertainty.

**Status: Phases 1–6 implemented; external APIs remain placeholders.** Open **[the local app](http://localhost:8000/)** or **[saved demo](http://localhost:8000/?demo=1)**. The English React/Leaflet workspace provides cultural discovery, source drawers, 1–5-day London proposals, owned saves/reload and narrow edits with conflict handling. Unknown hours/prices, opt-in estimated walking and source coverage stay visible. Search covers 422 London places and 20 destinations. No live provider integration is claimed. Phase 7 public deployment/hardening has not started. See [Phase 6 usage, tests and screenshots](docs/PHASE_6.md), [frontend setup](frontend/README.md), [Phase 5 planning](docs/PHASE_5.md), [provider gates](docs/PHASE_4.md) and [query labels for later review](docs/evaluation/PHASE_3_QUERY_REVIEW.md). No commit or push is authorized for the current batch.

## Proposed MVP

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
