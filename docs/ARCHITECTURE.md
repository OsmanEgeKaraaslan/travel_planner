# Architecture

Gemini 2.5 Flash is an additional server-selected native REST adapter behind the existing metered gateway; Mistral stays the default and no automatic paid fallback exists. See [Gemini](GEMINI.md). All live keys remain placeholders and limits are unchanged.

Turnstile is now mandatory for every new live AI admission, before reservation/dispatch. Local search/planning/demo remain independent. See [Turnstile](TURNSTILE.md). Keys remain placeholders and live execution remains off.

Audit Batch 4 adds an isolated local OpenTelemetry SDK/JSON exporter, request/run trace propagation, metadata-only stage spans, separate reported/bounded token accounting, and a process-local LRU/TTL query-embedding cache. Search results and mutations are never cached; PostgreSQL revalidates every filter/right check. Schema remains `0006_execution`; the additive owned run `model_usage` field is described by the saved Batch 4 API contract. [Batch 4](BATCH_4.md) records tests, local operation and best-effort telemetry limits. Stop before Batch 5; earlier boundaries below are historical.

Audit Batch 3 adds offline enforced retrieval quality gates, expanded frozen evaluation data, independent filter/evidence audits, parent-prefixed contextual chunks and assertion-scoped citation manifests. No database migration or public API change is required; schema remains `0006_execution`. [Batch 3](BATCH_3.md) records measured results and limitations. Stop before Batch 4. Earlier batch boundaries below are historical.

Audit Batch 2 adds exact initiating-request mutation scopes, durable canonical action keys and owned frozen mutation reviews. An out-of-scope saved-trip write stops the graph and settles its reservation; approval is a separate authenticated local transaction, never a model/provider resume. Review decisions bind owner, action hash, snapshot/diff, base revision and expiry, with cancellation serialized at the write boundary. Current local schema is `0006_execution`. See [Batch 2](BATCH_2.md) for tests and cooperative-deadline limits. Stop before Batch 3.

## Runtime and boundaries

Current implementation stops at Phase 6: React/TypeScript/Vite/Tailwind/Leaflet provide the local workspace over FastAPI/PostgreSQL search, bounded tools and deterministic provisional planning. Compiled assets are mounted read-only into the local API after its routes, with an API-independent Vite preview for offline demo/testing. Public Caddy/HTTPS/VPS below remain the future Phase 7 topology. External APIs are placeholders. See [Phase 6](PHASE_6.md) and [Phase 5](PHASE_5.md) for actual UI/API contracts, verification and provider-storage gates.

One deployable Python application, one PostgreSQL database and Caddy. React builds to static assets served by Caddy. The ingestion CLI shares Python code and runs on demand or by timer, with a database advisory lock preventing overlapping ingestions. No agent server, hosted LangGraph platform or distributed task infrastructure is required.

```mermaid
flowchart LR
  U[Browser: React + Leaflet] --> C[Caddy: HTTPS and static assets]
  C --> A[FastAPI application]
  A --> G[One LangGraph agent]
  G --> T[Typed tools and policy checks]
  A --> S[Retrieval / planning / persistence services]
  T --> S
  T --> E[Allowlisted external adapters]
  S --> P[(PostgreSQL + pgvector)]
  G --> P
  I[Scheduled ingestion CLI] --> W[Wikidata / permitted Wikimedia]
  I --> P
  U --> M[Configured map tile service]
```

The graph does intent/constraint interpretation, selective tool use and explanations. Services enforce all domain constraints and permissions. The browser cannot call private AI/search/directions APIs directly. Public OSM tiles are the explicit exception: no secret key, compliant browser fetches and visible attribution. Leaflet is a renderer, not a directions, geocoding or POI provider.

## Proposed repository structure

These paths are proposals, not files already implemented.

```text
README.md, AGENTS.md
docs/                         # this specification set
backend/
  pyproject.toml, uv.lock
  app/
    main.py, config.py
    api/                      # HTTP routes, session auth, SSE
    schemas/                  # Pydantic HTTP/tool contracts
    db/                       # SQLAlchemy models and sessions
    services/                 # retrieval, planner, validation, trips, budgets
    agent/                    # graph, bounded state, prompts, tool registry
    providers/                # LLM, embeddings, search, places, routes, transit
    ingestion/                # discover, normalize, resolve, publish, CLI
  migrations/                 # Alembic application schema
  tests/unit/, tests/integration/, tests/contract/, tests/evaluation/
frontend/
  package.json, package-lock.json
  src/
    api/, components/, features/chat/, features/discovery/
    features/itinerary/, features/map/, types/
  tests/
infra/                        # Dockerfiles, Compose, Caddyfile, timer examples
scripts/                      # checks, backup/restore and approved maintenance
data/demo/                    # licensed immutable artifacts, no live credentials
```

Use a supported stable Python and Node LTS release at implementation; lock exact compatible libraries after an install smoke test. SQLAlchemy 2-style sessions and Pydantic v2 contracts are the intended interfaces. SQL access stays in concrete repository/service functions; do not create a generic repository framework.

## Request lifecycle and persistence

`POST /api/v1/conversations/{id}/messages` authenticates ownership, validates constraints, checks idempotency and reserves worst-case budget in one database admission transaction. It appends the user message and run record, then returns `202 {run_id, events_url}`. A bounded task in the same API process executes the graph. `GET /runs/{id}/events` sends SSE progress and structured result events; HTTP polling `GET /runs/{id}` is a fallback. Reconnecting SSE never starts a new run or charges again. Persist terminal result and latest stage; do not require token-by-token replay. Use event IDs for persisted stage events, with heartbeat comments while connected.

MVP has one API worker and a maximum of two active AI runs globally. Database admission enforces limits even after restarts and across administrative commands. An in-process semaphore supplements, not replaces, admission. Work queued for more than 5 seconds is rejected before paid work. Do not hold database transactions while waiting for providers.

Persist authoritative messages, constraints, itinerary snapshots, runs, tool outcomes and reservations in application tables. A PostgreSQL LangGraph checkpointer stores small graph state in a separate schema using its supported schema setup/migration mechanism. Application state wins if a checkpoint disagrees. Checkpoints contain IDs and compact evidence, never full pages. Validate ownership before resolving a graph thread ID. Use safe serializer configuration; checkpointer setup runs as maintenance, not unrestricted runtime DDL. The official [Postgres saver documentation](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/README.md) describes supported setup and deserialization restrictions.

Conversation context is last 10 messages plus structured constraints, itinerary version and compact evidence references. Audit Batch 1 includes complete generated tool schemas in conservative UTF-8-byte input accounting: at most 16,000 input-token upper-bound units per call, within the unchanged 24,000 aggregate run ceiling and 6,000 output ceiling. Each request must also fit its existing per-call monetary reservation; no spending cap is raised. Unavailable provider tools are omitted from the model-visible schema. Full schemas consume more of the run budget, so complex conversations may stop earlier with an explicit limit. A factual rolling summary is optional within the same call budget; structured state must never be reconstructed solely from a lossy summary. Schema-version graph state. On crash, mark unfinished runs interrupted at startup, reconcile reservations, and allow an explicit new attempt. Do not automatically replay an uncertain paid call or duplicate a saved edit. Exactly-once external API execution is not assumed. See [Batch 1](BATCH_1.md).

## API contracts

All routes use versioned JSON contracts and request IDs; generate TypeScript types from OpenAPI in Phase 6. Query result pages have bounded limits and stable cursors. Errors use `{code, message, retryable, request_id, details}` with no stack traces. UUIDs are opaque identifiers, not authorization.

| Route | Purpose / behavior |
| --- | --- |
| `POST /sessions`, `DELETE /session` | Create anonymous session / erase owned user data and revoke cookie |
| `GET /capabilities`, `GET /quota` | Demo/live flags, city coverage, supported adapters and remaining allowance |
| `POST /conversations`, `GET /conversations/{id}` | Create/load owned chat and recent paginated messages |
| `POST /conversations/{id}/messages` | Bounded asynchronous turn; requires `Idempotency-Key` |
| `GET /runs/{id}`, `GET /runs/{id}/events`, `POST /runs/{id}/cancel` | Owned status, progress, cancellation |
| `POST /search/destinations`, `POST /search/places` | Typed read-only hybrid retrieval, separately rate-limited |
| `GET /places/{id}` | Sourced stable details; live checks require explicit metered run/tool action |
| `POST /itineraries`, `GET /itineraries/{id}` | Save validated proposal / load latest or owned revision |
| `PATCH /itineraries/{id}` | Allowed domain patch with expected revision/If-Match; 409 on conflict |
| `GET /demo/scenarios`, `GET /demo/scenarios/{slug}` | Read-only pre-generated content, no provider execution |
| `GET /health/live`, `GET /health/ready` | Process health / DB and required local model readiness |

400 invalid request, 401 missing/revoked session, 404 missing or unowned resource, 409 conflicting version/idempotency body, 422 unsatisfied input rules, 429 quota/concurrency, 503 disabled capability or unhealthy dependency. A domain-level infeasible plan is a structured result, not necessarily a server error. Never use GET to trigger billable work.

Mutations are owner-scoped and idempotent. Idempotency keys are unique per owner+operation and retained 24 hours; request body hashes reject key reuse with a different request. Trip save in a short transaction validates base version, inserts immutable revision, updates latest version and stores run result reference. A retry after checkpoint replay returns the saved result rather than writing another revision.

## Frontend state

Use React Router for views and TanStack Query for server state, caching and cancellation. Keep selected place/day and unsaved form state local to the relevant feature; avoid Redux initially. SSE updates query entries by run ID. Server itinerary revisions are authoritative; map and timeline derive from the same response. Display a revision diff before accepting broader changes when a narrow edit cannot meet constraints. Sanitize model Markdown and source text; no arbitrary HTML or model-generated frontend code.

## Architectural choices and alternatives

| Decision | Reason | Revisit when |
| --- | --- | --- |
| PostgreSQL for data, budget and lightweight coordination | One durable consistency boundary, lower operations burden | Measured throughput exceeds single VPS capacity |
| In-process bounded agent runs | Simpler than worker infrastructure at portfolio traffic | Restarts must preserve ongoing jobs or workload grows |
| Exact vector search first | Small city catalogue, correct metadata filtering | p95 search exceeds target at representative scale |
| Local embedding provider | No usage billing, reproducible indexing | CPU/RAM or relevance fails measured gate |
| Concrete external adapter interfaces | Testable provider replacement | Add adapter only for a real supported capability |
| Immutable trip revisions | Precise conversational changes and conflict safety | No foreseeable reason to discard history semantics |

The resulting service has a single point of failure and interrupted active runs during deployment. Backups and explicit interrupted-run behavior are sufficient for MVP; high availability is deferred.
