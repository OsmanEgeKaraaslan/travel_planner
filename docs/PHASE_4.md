# Phase 4 orchestration, tools and verification

Authorized on 25 October 2026, with explicit instructions to use placeholders, make no Git commit/push, and stop if credentials became necessary. **Phase 4 is implemented in placeholder mode.** Credentialed activation and real external-provider smoke tests remain pending; no mock is represented as a successful live integration. Phase 5 planning has not started.

## Available now

- One bounded LangGraph agent with owned conversations, messages, asynchronous runs, durable progress events, polling, SSE reconnect and cooperative cancellation.
- Explicit local tool runs using the real source-backed catalogue, search and stable details. Local mode needs no API key. Natural-language model-selected tool execution requires the currently disabled Mistral adapter; it is not simulated by a fake live chatbot.
- Typed tool inputs and shared evidence/result envelopes, source-listed official links, unknown ticket inventory, and explicit unsupported planner/load/save tools.
- Mistral, Brave, Geoapify and openrouteservice adapters behind a single metered fixed-endpoint HTTP boundary, with synthetic contract/failure tests. All four remain unsupported with the supplied placeholders.
- Three versioned static backend demos generated from the licensed local catalogue: destination discovery, London cultural interests, and official links with unknown inventory. Reading them has no graph/provider execution path.

The user-facing frontend is still a later phase. Inspect the backend at [localhost:8000/docs](http://localhost:8000/docs). The project remains on this PC in the folder recorded in [local setup](LOCAL_DEVELOPMENT.md).

## Persistence and authority

Migration `0004_agent` adds conversations, messages, runs, events, tool receipts and provider-minute counters. A composite conversation/owner FK prevents inconsistent run ownership. Every owned HTTP operation independently checks the principal; unknown and foreign identifiers return the same 404. Messages include their run ID so reloading a conversation can retrieve the associated result.

The supported PostgreSQL checkpointer has its own `graph_checkpoints` schema. Setup is executed only by the migration, including its required autocommit/concurrent-index steps; the web process does not run checkpointer DDL. Locked dependencies are LangGraph 1.2.17, checkpoint-postgres 3.2.0 and checkpoint 4.3.0. Checkpoint values use a JSON-only serializer that rejects object/pickle payloads. Thread IDs are server-generated run IDs and are never accepted as model/tool authorization parameters. No checkpoint execution/resume endpoint is exposed.

An advisory lock admits one agent worker process. PostgreSQL serializes run admission, quota checks, budget reservations and run creation. The executor has two threads, with at most two active runs globally and one per principal/network prefix. A second web worker can still serve local search, but cannot admit agent runs. Use the supplied single-worker command.

The graph alternates model decisions and allowlisted tools. A model may request only a typed action or finish with references to existing tool receipts. It cannot publish arbitrary final prose, invent result IDs, change ownership, select prices or grant capabilities. Responses use server-rendered summaries plus validated tool/source data. Retrieved instructions remain untrusted evidence; there is no shell, SQL, browser, arbitrary URL-fetch or booking tool. LangSmith tracing is explicitly disabled around graph execution.

## HTTP workflow

| Route | Behavior |
| --- | --- |
| `POST /api/v1/conversations` | Create an owned conversation, at most 50 retained/principal |
| `GET /api/v1/conversations/{id}` | Owned recent history, bounded pagination via `before` message UUID |
| `POST /api/v1/conversations/{id}/messages` | Requires Origin, CSRF and `Idempotency-Key`; returns 202 with run/status/event URLs |
| `GET /api/v1/runs/{id}` | Owned status/result; never executes a model/tool |
| `GET /api/v1/runs/{id}/events` | Owned persisted SSE events; `Last-Event-ID` replays progress only |
| `POST /api/v1/runs/{id}/cancel` | Requests cancellation; terminal runs remain terminal |
| `GET /api/v1/quota` | Own live-turn allowance and money ledger balances |
| `GET /api/v1/places/{id}` | Public licensed stable details; no implicit live checks |
| `GET /api/v1/demo/scenarios`, `GET .../{slug}` | Read-only static demo artifacts |

Start a session with `POST /api/v1/sessions`, retaining its cookie and returned CSRF token. Use the configured Origin (default `http://localhost:8000`) for mutations. Example message body:

```json
{
  "message": "Find London military history",
  "mode": "local",
  "task": "search_places",
  "arguments": {"query": "military history", "limit": 2}
}
```

Send a unique bounded `Idempotency-Key` header. An identical retry returns the original run without new dispatch; changing its body returns 409. Local `task: auto` returns `LIVE_MODEL_REQUIRED`, while explicit local tools and the separate search APIs work. `mode: live` fails closed with 503 while disabled. Historical details do not establish current visiting conditions.

SSE has a four-connection process limit, at most two per owner, periodic heartbeats and revocation checks. Disconnecting a stream does not imply cancelling a provider call; use the cancel route. Cancellation is checked between graph steps and during bounded response reads. A dispatched request may finish/bill before cancellation is observed; its exposure is already reserved. No polling, SSE reconnect or process recovery replays a billable call.

## Bounds and accounting

Limits are enforced outside model instructions: 12 graph steps, four model invocations, 12 tool attempts, 20 external gateway attempts, 90 seconds/run; 8,000 input and 1,500 output token ceilings/call and 24,000/6,000 per run. UTF-8 payload bytes plus a framing allowance conservatively bound input pieces; oversized context stops before a provider request. Tool-specific caps apply too. Evidence payloads and final bundles are bounded independently of prompt limits.

Live admission reserves a conservative envelope across all configured providers: maximum call prices, credits and HTTP request count. Money is integer USD micro-units, capped at USD 0.10/run, USD 1/global day and USD 10/global month. Anonymous live turns are limited to three/day and one/minute; invites allow 20/day. Persistent local/live runs additionally have principal/network admission limits (30/60 per minute; 100/day anonymous or 500/day invite, and 300/day/network) to bound stored work. Network prefixes are keyed, rotating seven-day HMACs; client-forwarded IP headers are ignored.

The ledger's existing reserve/dispatch methods can participate in the same admission/control transaction. Every outbound attempt records maximum exposure before HTTP. Known model token usage is priced using the reviewed configuration and safety margin. Missing usage, timeout, cancellation or malformed responses consume the conservative dispatch maximum. Unused reservation remainder is released only at termination. Restart recovery marks unfinished runs interrupted and settles unknown exposure conservatively; it never retries them. Recorded logical dispatches cannot be sent twice.

Provider limits use at most 80% of operator-confirmed allowances. A rolling 24-hour credit check includes settled consumption and in-flight exposure in one database snapshot, including prior admission-day accounts. Two adjacent minute buckets conservatively enforce rolling-minute request/credit limits. Three failures across that window open the breaker. These counters supplement the financial ledger; no paid fallback or automatic HTTP retry is implemented.

All paid work requires three independent gates: `ALLOW_LIVE=true`, usable credentials with current reviewed provider policy, and the database `live_enabled` switch. The switch is checked before each dispatch. Provider 401/403, server 429 or accounting anomalies switch live execution off until operator review; no automatic retry can violate provider backoff. Local search/demos continue working. Mid-period ledger cap changes require explicit review rather than silently changing existing accounts.

## Provider behavior and remaining gates

| Tool/provider | Implemented behavior | Current state |
| --- | --- | --- |
| Mistral Small `mistral-small-2603` | Typed action selection, `reasoning_effort=none`, bounded requests/usage reconciliation | Unsupported; placeholder only |
| Brave | Fixed search endpoint, server-scoped official-site queries when possible, safe URL leads; snippets/titles omitted from durable results | Unsupported; account/usage/storage rights unverified |
| Geoapify visiting | Nearby lookup must match Wikidata identity and coordinates; contradictory raw schedules retained as conflicting | Unsupported; date-specific/holiday windows, prices and closure remain unknown |
| Geoapify restaurants | Radius/cuisine filtering, duplicate removal, attribution; hours, price and dietary suitability unknown | Unsupported; placeholder only |
| openrouteservice/HeiGIT | Walk/drive legs or <=64-cell matrix, longitude/latitude order, unreachable cells unknown, no invented geometry | Unsupported; placeholder only |
| Tickets | Source-listed official website links, always unknown inventory and price | Local partial result; no inventory adapter |
| Planner/load/save | Registered typed unsupported responses | Phase 5 required |

No generic official-page reader, transit adapter, dynamic-traffic claims or restaurant review ingestion is enabled. Raw opening schedules are not parsed into fabricated date-specific windows. Generic source website links are not claimed to be a verified booking page. Route estimates are provider-reported, not guaranteed arrival times.

Routing targets the current `api.heigit.org/openrouteservice/v2` host, following the [official migration notice](https://ask.openrouteservice.org/t/deprecating-api-openrouteservice-org-in-favour-of-api-heigit-org/7912), rather than the deprecated host scheduled for shutdown. HTTP allows only fixed HTTPS endpoints, no redirects/proxy-environment inheritance, bounded JSON bodies and identity encoding. It never automatically visits search-result or official-site URLs. Error responses/logs omit keys, request details and raw provider bodies.

Are these paid APIs? [Mistral](https://docs.mistral.ai/models/mistral-small-4-0-26-03) bills token usage. [Brave](https://brave.com/search/api/) advertises prepaid usage with a limited free monthly allowance. [Geoapify](https://www.geoapify.com/pricing/) has a free quota and paid plans. [HeiGIT/openrouteservice](https://api.heigit.org/) supplies a free Standard key with quotas. Account eligibility, billing and rights still require review; no price from this paragraph enables spending. The example configuration deliberately uses zero limits, expired review and false rights flags.

## Configuration and local operations

The ignored `.env` now contains clearly marked placeholders and `ALLOW_LIVE=false`. The ignored `.local/provider-policy.json` contains an empty provider configuration. The public [policy example](../provider-policy.example.json) contains no secret or valid activation. API containers receive provider settings explicitly and mount the private configuration read-only; ingestion/evaluation do not inherit provider credentials.

From the project root:

```sh
docker compose build api test ingest migrate evaluate
docker compose --profile maintenance run --rm migrate
docker compose up -d --wait db api
docker compose --profile test run --rm test
```

Local operator commands (in `backend/`, via `uv run --env-file ../.env python -m app.agent_ops`): `status`, `disable-live`, `prune`, `generate-demo --output PATH --model-dir PATH`. These do not call external providers. Generating demos uses local search and saved source evidence. Docker images include the checked-in `backend/data/demo/scenarios.json` artifact with licence/attribution manifests.

Later activation is deliberately a separate operation: obtain keys, review current account quota/privacy/storage/billing, copy the policy example to the ignored local path and enter verified values, set `ALLOW_LIVE=true`, restart the API, then use `enable-live` locally. The command rejects placeholders or missing reviews. Normalize provider quotas into the configured worst-case credit unit (routing uses 64 units/call; translate request limits accordingly and use the stricter applicable endpoint allowance). Model request allowances must also respect its maximum per-call token envelope. Caps/prices are operator settings, not model arguments. Keep provider billing hard caps as a separate backstop.

Before public activation, run one explicitly authorized real test per adapter through `mode: live` owned API runs and inspect ledger settlement/account terms. These tests were **not** run here because the user requested placeholders and has no keys. Replacing placeholders alone does not bypass the policy, price, switch or budget gates.

## Retention and verification

Run tool payloads, events, checkpoints and duplicated request text are removed/redacted after seven days, in bounded batches. Messages have a 30-day maximum. Revoking a session requests cancellation and removes owned conversation/run content once its exposure is settled. A five-minute in-process janitor and the operator `prune` command provide cleanup; while the app is stopped, cleanup runs when maintenance resumes. Financial metadata is retained separately; no conversation text or provider key is written to its ledger. Backups require their own retention policy in deployment.

Actual verification results are recorded in `docs/evaluation/phase4-verification.json`, the sanitized [HTTP smoke](evaluation/phase4-http-smoke.json) and generated [OpenAPI](evaluation/phase4-openapi.json). Tests use real PostgreSQL/pgvector, JSON-only PostgreSQL checkpoints and synthetic HTTP transports. They cover selective discovery, ownership, replay, cancel/restart, schema errors, unsupported planning, hostile source/model data, quotas, rolling boundaries, missing rights, provider faults, uncertain exposure and static demos. Fixture tests are not claimed as credentialed integrations.

Verified on 25 October 2026:

| Check actually run | Result |
| --- | --- |
| `ruff format --check app tests migrations` | Passed; 51 Python files |
| `ruff check app tests migrations` | Passed |
| `mypy app` | Strict mode passed; 30 application modules |
| `docker compose build api test ingest migrate evaluate` | All five targets built |
| `docker compose --profile test run --rm test` | **157 passed**, no skips, in 20.65 seconds |
| Migration from empty, development upgrade and downgrade/upgrade regression | Passed against PostgreSQL/pgvector with isolated checkpoint schema |
| Real local HTTP workflow | Local hybrid tool run, cited results, history/run linkage, replay/conflict, owned SSE, revocation and foreign-owner denial passed |
| Terminal event atomicity | Run completion and final SSE event become visible in the same transaction |
| Static artifact generation/loading | Three scenarios; no live execution path |
| `python -m app.agent_ops status` | Live switch false; no configured providers; external tools unsupported |
| Environment/Git audit | Actual keys are placeholders; `.env` and private policy ignored; examples eligible; no private contact/session secret in Git-visible files |

The final source catalogue still has 422 active places, 20 destinations, 909 published documents and 2,176 historical/current vectors. The production-local ledger contains zero provider dispatches and zero live runs. The temporary HTTP verification sessions were revoked and their conversations/checkpoints removed. Only the local API/database are left running; the isolated test database is stopped.

No paid external API request, purchase, booking, Git commit or push was made. The source-backed catalogue remains intact. **Stop before Phase 5.**
