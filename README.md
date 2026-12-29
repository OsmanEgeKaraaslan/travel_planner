# Fieldtrip — a grounded AI trip planner for London

Describe a London trip in your own words and get a day-by-day proposal with catalogue-backed stops, walking and budget constraints, route evidence, and a review step before saving edits. The model interprets the request and suggests places. The planner checks what it can and labels estimates and missing evidence.

## Try it without keys

Use Node.js 24.22.1 (pinned in `frontend/.nvmrc`) and npm. From the repository root, run the following commands.

```bash
cd frontend
npm ci
npm run build
npm run preview
```

Open [the saved demo](http://127.0.0.1:4173/?demo=1). Explore the two-day plan, play a recorded edit that preserves day two, and open the infeasible example to see what happens when two required stops conflict with a zero-metre walking limit. The plan, timeline and edit work with API requests and external network access blocked. Basemap tiles and external source pages need a connection.

![Plan view](assets/plan.png)

| Day timeline with real TfL legs | Evening programme and dinner | Optional ideas from the travel guide |
| --- | --- | --- |
| ![Timeline](assets/timeline.png) | ![Evening](assets/evening.png) | ![Ideas](assets/ideas.png) |

## What the evaluation found

I ran 30 newly written London requests through the app and sent the same opening prompts directly to the configured Gemini endpoint. The app produced 13 provisional itineraries, seven drafts needing clarification, and ten responses without an itinerary. Direct Gemini returned all 30 text replies and had a lower median response time (3.8 seconds versus 9.7 seconds). Several of its walking and access claims lacked route-provider evidence.

After improving the handling of missing stops and follow-up instructions, the app rerun produced 11 provisional itineraries, ten drafts needing clarification, one explicit infeasible result, and eight responses without an itinerary. The planner suggested substitutes for three of the six unmatched-stop cases. Two live follow-ups accepted a substitute and scheduled it. [Evaluation methods, evidence and reproduction](backend/data/evaluation/README.md)

## How it works

```mermaid
flowchart LR
    U[User message] --> A[Understand<br/>LLM, strict JSON]
    A --> R[Retrieve<br/>catalogue search]
    R --> P[Propose<br/>LLM names places]
    P --> G[Ground<br/>match names to the<br/>verified catalogue]
    G --> S[Schedule<br/>deterministic planner]
    S --> T[Real legs<br/>TfL / ORS]
    T --> N[Narrate<br/>LLM, cited excerpts]
    G -. unverified names .-> X[Reported, never planned]
```

1. **Understand** – the model turns recent conversation into a typed trip request. Server checks reinforce explicit constraints such as walking limits, date corrections and wheelchair use. A missed or ambiguous request can still need clarification.
2. **Retrieve** – hybrid search (PostgreSQL full text + pgvector embeddings) finds catalogue places that match *specific* interests ("Roman history" → the Guildhall amphitheatre, London Wall).
3. **Propose** – the model names stops and alternates from its own knowledge, given those verified finds as hints.
4. **Ground** – match names against catalogue records, aliases and guide listings. If a required stop is unresolved, ask for clarification or offer grounded alternatives for the user to choose.
5. **Schedule** – a bounded deterministic planner places visits, floating meal breaks and evening stops inside the day's window, respecting reported opening hours, a 10:00–17:00 assumption for venues without hours, holiday closures, walking limits, must-sees and arrival/departure times.
6. **Check routes** – TfL or openrouteservice can replace estimated connections when evidence is available. Venue accessibility and complete step-free access can still be unknown.
7. **Narrate** – the model explains each stop using only numbered, cited source excerpts, in the user's language.

The app stores typed run receipts and revisioned itineraries. A saved edit can be reviewed before it is applied.

## Data

The planner builds its London catalogue automatically from open data. Route providers supply journey information under their own terms.

| Source | Used for | Licence |
| --- | --- | --- |
| Wikidata | Places, types, coordinates, aliases, "no longer standing" checks | CC0 |
| Wikipedia | Descriptions and cited excerpts | CC BY-SA 4.0 |
| Wikimedia Commons | Attributed photos | Per file |
| Wikivoyage (London guide) | Which places visitors find worth it; nearby "things to do" ideas | CC BY-SA 4.0 |
| Wikidata areas of London | Districts and boroughs for "staying in…", "keep to…", "avoid…" | CC0 |
| OpenStreetMap (Overpass) | Opening hours | ODbL |
| TfL Unified API, openrouteservice | Live travel times | Provider terms |

The catalogue holds about 1,000 active London places. Places that were destroyed, never built, or are not places to visit (organisations, events, wards) are withdrawn by type rules at ingestion.

The catalogue learns from its gaps: `ingest gaps` collects the names the model proposed that could not be grounded, plus travel-guide listings without a Wikidata ID, and resolves them in Wikidata (the name must match, the place must be in London and, for a listing, within 500 m of it). `ingest run --extra` then checks them like any other place. Nothing a model says is published without a Wikidata record.

## Guardrails

- **Grounding** – plans only contain catalogue places from permitted sources.
- **Deterministic facts** – times, routes, hours, budgets and authorisation never come from the model.
- **Evidence labels** – interpreted needs can be applied, partly applied, unapplied or unverifiable. Meal and accessibility evidence stays explicit.
- **Budgets and quotas** – per-run, per-user, daily and monthly spend caps, provider call caps, a circuit breaker, Turnstile bot checks and rate limits.
- **Privacy** – no tracking, owned saves behind a browser cookie, a "Delete my data" control.

## Tech stack

Python 3.12 · FastAPI · LangGraph · Pydantic · SQLAlchemy / Alembic · PostgreSQL 17 + pgvector · local BGE-small embeddings (ONNX) · Gemini (Mistral selectable) · React 19 · TypeScript · Vite · Tailwind · Leaflet · Docker Compose · pytest · Vitest · Playwright

## Running locally

Use Docker Desktop, Node.js 24 and npm. The commands below assume a Bash shell in the repository root. If you already have a local `.env`, keep it and update only the settings you need.

```bash
cp -n .env.example .env
mkdir -p .local && cp -n provider-policy.example.json .local/provider-policy.json
```

Set `DATABASE_PASSWORD`, `SESSION_SECRET` and `WIKIMEDIA_USER_AGENT` (with contact information) in `.env`. Keep credentials out of Git.

```bash
cd frontend && npm ci && npm run build && cd ..
docker compose up -d api      # http://localhost:8000
```

Build the catalogue (Wikimedia rate limits apply; the run can be resumed with `--resume <run id>`):

```bash
docker compose --profile maintenance run --rm ingest download-model --model-dir /models/bge-small
docker compose --profile maintenance run --rm ingest wikivoyage
docker compose --profile maintenance run --rm ingest run --model-dir /models/bge-small --report /reports/latest.json
docker compose --profile maintenance run --rm ingest hours
docker compose --profile maintenance run --rm ingest areas
# Later: add places plans asked for that the catalogue lacked
docker compose --profile maintenance run --rm ingest gaps --report /reports/gaps.json
docker compose --profile maintenance run --rm ingest run --model-dir /models/bge-small --extra /reports/gaps.json --report /reports/latest.json
```

Live planning needs `ALLOW_LIVE=true`, `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and, for real travel times, `TFL_API_KEY` / `ORS_API_KEY`. For local use only, `TURNSTILE_DISABLED=true` and `LOCAL_LIVE_TURNS` skip the bot check and raise the daily turn allowance. Without keys, catalogue search and the manual planner still work, and `http://localhost:8000/?demo=1` shows a saved example.

Tests:

```bash
docker compose --profile test run --rm test      # pytest against PostgreSQL + pgvector
cd frontend && npm test && npm run build
```

The [portfolio evaluation](backend/data/evaluation/README.md) describes a network-free regression suite, the browser demo checks and the separate live comparison.

## Project layout

```
backend/app/          FastAPI app, agent, trip pipeline, planner, ingestion, search
backend/tests/        pytest suite (real PostgreSQL + pgvector)
backend/migrations/   Alembic migrations
frontend/src/         React workspace (chat, plan timeline, map)
deploy/               Production Compose, Caddy and backup/monitoring templates (not deployed)
scripts/              Evaluation and release-check scripts
```

## Limitations

- London only, and only places in the catalogue: some popular spots (Sky Garden, Camden Market, independent bookshops) are not covered yet; the app says so when the model suggests them.
- Reported hours are often incomplete. A planned visit may rely on a stated daytime assumption.
- Restaurants are not recommended: meal breaks link to a map search, because open data on diets and quality is too sparse to stand behind.
- Nearby ideas are screened for some seasonal and audience restrictions. Performance dates and ticket inventory remain unverified.
- Price allowances and unknown fares can prevent a verified budget, even when a plan includes free stops.
- Not deployed publicly; the `deploy/` templates were only rehearsed locally.
