# Fieldtrip frontend — Phase 6

English React/TypeScript/Vite/Tailwind interface for the existing source-backed backend. Leaflet provides the map. No provider API key belongs in this directory or a `VITE_` variable.

## Local use

The completed local app is served by FastAPI at **http://localhost:8000/**; the saved demo is **http://localhost:8000/?demo=1**. Use `localhost` for this entry point because the backend checks that exact Origin. Existing data/model volumes and private root `.env` are retained. Start Docker Desktop first.

From this directory, with Node.js/npm installed:

```powershell
npm ci
npm run build
cd ..
docker compose build api
docker compose up -d --wait db api
```

Node **24.22.1** and npm **11.19.1** were actually used. Dependencies are exact-pinned and `package-lock.json` is included. `.nvmrc` records the tested Node version. Building creates ignored `frontend/dist`; Compose mounts only that directory into the API read-only. This is local development setup, not the Phase 7 public deployment configuration. No migration beyond `0005_planning` is required for Phase 6.

For frontend iteration: `npm run dev` serves http://localhost:5173. For the compiled frontend independently of the API: `npm run preview` serves http://localhost:4173. Its `?demo=1` page works with the API unavailable. The development/preview proxy forwards `/api` to the loopback backend and rewrites only its explicit local Origins; foreign Origins remain rejected. It does not enable permissive CORS.

## Contracts and artifacts

- `npm run generate:api` regenerates `src/generated/api.d.ts` from the current public `docs/evaluation/batch2-openapi.json` snapshot. Export it from backend source first with `python -m app.export_openapi --output ../docs/evaluation/batch2-openapi.json` in `backend/` (no credentials or running database needed). `npm run check:api` detects generated-type drift and is part of every build. Search, details, web-lead and route run receipts are discriminated by tool name; the UI consumes generated search/detail/review types. Remaining legacy tool payloads are explicitly generic. Default-factory response fields are strengthened in response-only aliases. Historical Phase 6 and Batch 1 snapshots remain unchanged.

Batch 2 adds **Preview change before applying** to saved-trip edits. Reviews survive reload, show an exact diff, and require explicit approval plus provisional consent where needed. Rejecting changes nothing. Reviews expire after ten minutes; only their UUID is stored locally. The current local backend schema is `0006_execution`; use the migration instructions in [Batch 2](../docs/BATCH_2.md). Stop before Batch 3.
- `npm run sync` copies the versioned `phase6-demo-v1` artifact from `backend/data/demo/scenarios.json`. No provider or ingestion call runs during this step/build. The older Phase 5 artifact is archived beside it.
- `src/generated/demo.json` is source-backed static example data with licence/revision/attribution manifests. UI filtering and recorded edit playback in demo mode never call the API or recompute a plan. Fixed demo dates are not current visiting advice.

## Test commands

```powershell
npm run test
npm run typecheck
npm run format:check
npm run build
npm run test:browser
```

Browser tests use a fresh headless Chrome context and a loopback preview server. Set `PHASE6_BROWSER` to a Chrome/Chromium executable if Chrome is installed elsewhere. There are no paid calls. Most failure cases use explicitly mocked transport; one complete discovery → proposal → save → edit → reload journey uses the real local API/database. Test sessions are isolated from the user's browser cookie. Tracing/video are off to avoid recording authentication headers. Private runner output is ignored under `frontend/test-results` and `.local`.

## Map and privacy

Street tiles load only when **Load street map** is selected. Standard OSM tiles need no key. Attribution stays visible, tile requests use the ordinary browser UA/Referer and HTTP cache behavior, and there is no prefetch/download feature. All connectors remain dashed and labelled; no street route geometry is fabricated. Overlapping screen targets are grouped without changing coordinates; grouped markers expose individual source IDs in an accessible popup. The list/timeline offers the same selections and source details.

Optional browser-public tile settings are in `.env.example`; another service requires its own correct credit text, HTTPS credit URL and policy review. Do not put Mistral, Brave, Geoapify, ORS keys, session secrets or private operator contact into browser configuration. Provider keys remain in the ignored root `.env` on the server. CSRF stays in memory; localStorage contains only validated resource UUIDs. Search text and conversation history come from the owned backend.

See [the Phase 6 report](../docs/PHASE_6.md) for actual test results, policy sources, screenshots and limitations. Phase 7 has not started; no commit or push is authorized.


Batch 4 adds optional structured `model_usage` metadata to owned run responses. Generated frontend contracts now use `docs/evaluation/batch4-openapi.json`; no user-flow change or browser API key is required. See [Batch 4](../docs/BATCH_4.md) for local observability/cache controls. Stop before Batch 5.

Turnstile loads only when live AI is selected; its public key comes from backend capabilities, and proofs stay in memory/header transport. See [setup and verification](../docs/TURNSTILE.md). Current generated contracts use `turnstile-openapi.json`. For direct-app browser checks, set `PHASE6_BASE_URL=http://localhost:8000`; the default remains Vite preview.

The live-AI toggle displays the server-selected model when capabilities provide it. Model selection is an operator setting, never an arbitrary browser model ID; see [Gemini support](../docs/GEMINI.md). Screenshots from journey tests now default to ignored `.local/browser-screenshots/<run timestamp>`; set `PHASE6_SCREENSHOT_DIR` only for deliberate artifact exports.
