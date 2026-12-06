# Fieldtrip — a grounded AI trip planner for London

Describe a trip in your own words ("2 days from December 18, we love art museums, medieval history and the river, out until 9pm") and get a day-by-day London plan that a traveller can actually follow: real public-transport times, opening hours where they are known, meal breaks, evening programmes and the reasons each stop was chosen.

The language model decides **what** is worth visiting. Code decides **what is true**: every place must exist in a verified catalogue, and times, routes, hours, holiday closures, diet and accessibility needs are enforced deterministically. A place the model invents, or one that no longer stands, cannot reach a plan.

![Plan view](assets/plan.png)

| Day timeline with real TfL legs | Evening programme and dinner | Optional ideas from the travel guide |
| --- | --- | --- |
| ![Timeline](assets/timeline.png) | ![Evening](assets/evening.png) | ![Ideas](assets/ideas.png) |

## Why not just ask an LLM?

I ran the same 25 realistic requests (history buffs, a wheelchair user, a halal family, a late arrival, a layover, night owls, three in Turkish, …) through Gemini 2.5 Flash alone and through this app.

| | Gemini alone | This app |
| --- | --- | --- |
| Choice of places (reviewer score, 1–5) | **4.7** | 3.5 → improved by the propose-and-ground design below |
| Feasibility (reviewer score, 1–5) | 3.6 | **4.4** |
| Wrong weekdays in the plan | 19 in 6 of 25 answers | 0 (dates are computed) |
| Christmas Day travel and closed venues | Eurostar and the British Museum on 25 Dec | Indoor venues not planned on 24–26 Dec, 1 Jan |
| Travel times | Guessed | TfL / openrouteservice, 84–91% of legs |
| Model-suggested places that could not be verified | Not checked | **5%**, reported and never planned |

Gemini alone picks great places but makes mistakes a traveller would hit; the app keeps the model's taste and adds verification. Scores in the first two rows are one reviewer's reading, not a blind study.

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

1. **Understand** – the model turns the message into a typed request (dates, interests, places already seen or unwanted, disliked themes, where the user stays and how far they will travel, areas to keep to or avoid, diet, accessibility, pace, daily hours, cuisines). Code backs it up: a wheelchair or children mentioned anywhere are always applied, a date the user wrote overrides a misread one, an interest the user never mentioned is dropped, and places already seen or unwanted are excluded from the plan. Area names are resolved against Wikidata's London districts and compass regions ("West London", "south of the river"), and every candidate is then kept or dropped by code, not by the model.
2. **Retrieve** – hybrid search (PostgreSQL full text + pgvector embeddings) finds catalogue places that match *specific* interests ("Roman history" → the Guildhall amphitheatre, London Wall).
3. **Propose** – the model names stops and alternates from its own knowledge, given those verified finds as hints.
4. **Ground** – each name is matched to the catalogue (close-name rules, Wikidata aliases, travel-guide listing names). Anything that cannot be matched is reported to the user and never planned.
5. **Schedule** – a bounded deterministic planner places visits, floating meal breaks and evening stops inside the day's window, respecting reported opening hours, a 10:00–17:00 assumption for venues without hours, holiday closures, walking limits, must-sees and arrival/departure times.
6. **Real legs** – TfL journey times (step-free when needed) or openrouteservice walking times replace estimates; the plan is re-laid in the same order.
7. **Narrate** – the model explains each stop using only numbered, cited source excerpts, in the user's language.

Three model calls per plan. Each step is stored as a run receipt, so plans can be replayed and audited.

## Data

All data comes from automated ingestion of openly licensed sources; nothing is scraped and no place list is hand-written.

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
- **Honest needs** – every request detail is listed as applied, partly applied, not applied or not verifiable (e.g. "halal food: meal breaks link to a map search; restaurants are not checked").
- **Budgets and quotas** – per-run, per-user, daily and monthly spend caps, provider call caps, a circuit breaker, Turnstile bot checks and rate limits.
- **Privacy** – no tracking, owned saves behind a browser cookie, a "Delete my data" control.

## Tech stack

Python 3.12 · FastAPI · LangGraph · Pydantic · SQLAlchemy / Alembic · PostgreSQL 17 + pgvector · local BGE-small embeddings (ONNX) · Gemini 2.5 Flash (Mistral selectable) · React 19 · TypeScript · Vite · Tailwind · Leaflet · Docker Compose · pytest (644 tests) · Vitest · Playwright

## Running locally

Requirements: Docker Desktop and Node.js 20+.

```bash
cp .env.example .env          # set DATABASE_PASSWORD, SESSION_SECRET, WIKIMEDIA_USER_AGENT (with a contact)
mkdir -p .local && cp provider-policy.example.json .local/provider-policy.json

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
docker compose --profile test run --rm test      # ruff, mypy and pytest against PostgreSQL + pgvector
cd frontend && npm test && npm run build
```

`scripts/trip_eval.py` runs the scenario comparison against a running app.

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
- Opening hours are known for about 30% of visits; the rest use a stated 10:00–17:00 assumption.
- Restaurants are not recommended: meal breaks link to a map search, because open data on diets and quality is too sparse to stand behind.
- "Things to do" ideas lean towards theatres and ignore the season.
- Prices and ticket availability are never claimed.
- Not deployed publicly; the `deploy/` templates were only rehearsed locally.
