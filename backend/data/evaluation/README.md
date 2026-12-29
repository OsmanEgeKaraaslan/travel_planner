# Portfolio evaluation

Fieldtrip is a London planner that combines model-assisted recommendations with a catalogue, deterministic scheduling, and explicit route evidence. This page records how to reproduce the portfolio checks and how to interpret the live comparison.

## Reproduce without API credentials

Use Python 3.12 with uv and Node.js with npm. Dependency installation can require a package registry connection. The checks below make no paid provider calls and use neither an ingested database nor environment keys.

```bash
cd backend
uv sync --frozen --no-install-project --group dev
uv run --frozen --no-install-project python -m pytest -q \
  tests/test_portfolio_evaluation.py tests/test_planning.py tests/test_visit_evidence.py
PYTHONPATH=. uv run --frozen --no-install-project python tests/planning_benchmark.py
```

The frozen backend checks look at actual visits, evidence and distances in the output. They check a provider-reported fixture leg, a short exterior stop without an admission price, a zero budget with an unknown admission price, a closed venue, and the saved demo snapshots. The wider planner tests use an independent schedule oracle for timing, distance, price and duplicate-visit assertions. Fixture route receipts and prices are explicitly synthetic. Expected outcomes are written in advance as code assertions. The live recommendation judgments have no external or blind rater.

```bash
cd frontend
npm ci
npm run build
npm test
npx playwright install chromium
npm run test:browser -- --grep 'static demo and edit playback'
```

The browser checks run desktop and mobile flows against Vite preview. They block API requests and external HTTPS, verify zero API requests, play the saved edit, compare the second day before and after, and display and reset the infeasible example. To browse manually, run `npm run preview` and open [the saved demo](http://127.0.0.1:4173/?demo=1).

The portfolio verification run passed 118 backend checks, all 54 Vitest checks and both browser viewport checks. In the five-sample offline benchmark, the 30-candidate fixture scheduled 23 visits on every run. Its slowest run was 3.47 seconds in the local Docker test image. The fixture made zero external calls and incurred zero provider cost.

## Live comparison from 14 December 2026

The [30 frozen prompts](portfolio-prompts.json) include London bases from Brixton to Finchley, different walking limits, a £0 budget, date and time changes, wheelchair access, and conflicting requirements. Each case has a named anchor for an observable relevance check. Seven app follow-ups reuse the preceding conversation. Direct Gemini receives the identical initial text without app instructions, history, catalogue results or routing tools.

| Observation | First app run | App rerun | Direct baseline |
| --- | ---: | ---: | ---: |
| Provisional itineraries | 13 | 11 | — |
| Drafts needing clarification | 7 | 10 | — |
| Explicit infeasible report | 0 | 1 | — |
| Opening responses without an itinerary snapshot | 10 | 8 | — |
| Requested anchor scheduled | 20 | 21 | — |
| Opening text replies | — | — | 30 |
| Median opening latency | 9.66 s | 7.12 s | 3.79 s |

The first app run recorded 68 provider-reported and 37 estimated route legs across its opening plans. The rerun recorded 45 provider-reported and 62 estimated legs. These labels describe the evidence behind a connection. Venue access and day-specific visiting facts still require their own evidence. Named anchors offer a limited relevance measure. For example, the app served a coherent local Whitechapel trip and sent the Woolwich trip to Kew on day two.

The rerun offered substitutes for three of six unmatched required stops. Two separate live follow-ups accepted suggestions and scheduled the selected replacement. It also used smaller session batches to avoid exhausting the proposal allowance. Latency and outcome changes include differences in route evidence, the model's replies and session layout.

The direct run reported 1,447 input and 30,414 visible output tokens across 30 calls. The app rerun recorded 93 model calls across its 37 turns. The local ledger accounted for $0.130306 in USD budget units for those turns. That number measures the app's accounting, not an invoice or the cost of the direct calls. Both arms requested the configured `gemini-2.5-flash` endpoint. Direct responses reported `gemini-3.5-flash-lite` as the served version, and the app did not record that provider field.

Use these results to illustrate bounded planning and evidence handling. This comparison does not establish across-the-board superiority, a hallucination rate, or a lower bill than direct Gemini.
