# Phase 6 — local frontend and maps

Implemented under the user's explicit Phase 6 approval, with all model/search/places/directions APIs kept as placeholders. The UI is **English**, as specified in the product requirements. “Fieldtrip” is a local prototype name, not a purchased domain or published brand. No commit, push or public deployment is authorized. Stop before Phase 7.

## Delivered behavior

- A responsive React/TypeScript/Vite/Tailwind workspace: cultural discovery/conversation panel, source-backed recommendation cards, date/preferences drawer, London itinerary/timeline, synchronized Leaflet map and mobile Discover/Journey/Map tabs.
- Local discovery runs the existing bounded agent with an explicit search tool, showing saved progress with SSE plus authoritative polling and a cancel control. Free-form AI remains visibly unavailable until the server declares it available. A future live toggle requires the server capability, active quota and deliberate user selection; the default remains local. There is no API-key input in the browser.
- Form constraints include 1–5 dates, daily times, pace, adults, walking/day and per-leg limits, total GBP budget, meal breaks, exclusions and strict verification/accessibility requirements. Estimate consent defaults off. Defaults and the absence of a hotel start/return are shown; drive/transit are not offered as working alternatives. Missing provider facts can produce a provisional plan, clarification or no feasible visits.
- Save requires explicit acceptance of uncertainty. Saved trips are owned by the existing opaque cookie and reload from the backend; the client stores only resource UUIDs. CSRF stays in memory. Normal reload restores the latest saved trip/conversation and resumes an admitted run rather than dispatching it again.
- Narrow replace/remove/lock/reorder controls use stable item/day IDs and the current revision. Replacement options come from the catalogue and exclude existing trip visits. The same edit key is retained on a transport retry. A 409 preserves the displayed plan and offers an explicit latest-version reload. Change review names added/removed visits, shows changed fields and changed local times, and obtains an owned historical base revision when needed.
- Cultural detail drawers show revision/licence/attribution manifests, safe external source/official links and **unknown** hours, admission, ticket availability and accessibility. Retrieved text is ordinary escaped React text; no remote HTML is executed. Destination profiles retain discovery-only coverage; the action to build a trip explicitly says London.
- Loading, empty, provisional/partial, quota, offline, invalid session, provider denial, cancellation, interrupted run and version conflict are distinct states. Failed writes are not automatically repeated; an explicit same-request retry reuses its key. Starting a different request is a deliberate action. Unsaved proposals are not restored after closing/reloading the page; finish saving before discarding a tab.

## Static demo and map truth

The frontend bundles five versioned source-backed scenarios. `?demo=1` skips API initialization entirely. Its search is labelled a filter over saved examples, and **Play saved edit** plays a pre-generated removal while preserving day two. It does not pretend to run a planner, model or live provider offline. `npm run preview` can serve these assets independently of a stopped/unavailable API.

For Phase 6, the planning examples were regenerated from an **automatic eight-place geographic sample** of existing permitted central London records within 1.2 km of the configured city point (51.5074, −0.1278). No production POIs were manually listed or inserted. The initial saved plan has four visits and three estimated connecting legs per day, plus a meal block. Every visit retains its source manifests. This is an illustrative, provisional example for fixed May 2027 dates, not a verification of future access. `phase6-demo-v1` is current; the previous `phase5-demo-v1` file is preserved as `backend/data/demo/phase5-scenarios.json`.

Pins share exact server item/place IDs with the list/timeline. Screen-overlapping targets are grouped into a nearby-places popup without altering their source coordinates. Keyboard/list selection provides the same action. Map layout is refitted when a hidden mobile Map tab becomes visible. Connecting lines always use real endpoint coordinates with dashed estimated styling; they are **not traversable street geometry**. Unsupported routing/inventory cannot become verified by drawing a line.

Street tiles are optional and requested only after **Load street map**. The selected standard [OSM tile policy](https://operations.osmfoundation.org/policies/tiles/) was checked on 26 October 2026: use its HTTPS template, visible copyright attribution, ordinary browser User-Agent/Referer and normal HTTP caching; no prefetch, bulk download or cache-bypass feature. Attribution remains visible at mobile sizes. Custom HTTPS tile services require explicit public credit text/URL and their own policy review. No backend provider key is exposed as a tile token. Automated tile-failure checks abort tile traffic; there is no claim that a real directions integration was tested.

## Local serving and contracts

The running app is **http://localhost:8000/** and its saved demo is **http://localhost:8000/?demo=1**. The API docs remain at `/docs`. Use `localhost`, matching the configured allowed Origin. Frontend build artifacts live in ignored `frontend/dist`, mounted read-only into `/app/frontend`; FastAPI mounts that explicitly configured directory after API routes. A missing build leaves the API available instead of exposing project files. `.env`, backend sources and traversal paths are not served. No new database migration is needed; readiness remains `0005_planning`.

Vite dev (5173) and preview (4173) are loopback-only developer tools with `/api` proxying; the explicit local Origin rewrite does not grant arbitrary-origin access or broad CORS. Production Caddy/HTTPS/image packaging is Phase 7, not part of this local setup.

Exact dependency versions and the npm lockfile are included. Actual runtime: Node 24.22.1/npm 11.19.1. `openapi-typescript` generates public API contracts; a build-time comparison checks them against the saved public Phase 6 schema. Build synchronization copies only the permitted static demo artifact. Local fonts/CSS/SVG assets do not depend on third-party font/image services. The map is a separate lazy-loaded chunk.

## Verification and practical limits

Actual results are recorded in [sanitized verification](evaluation/phase6-verification.json). Backend regression: **279 passed in 49.20 seconds**, real disposable PostgreSQL/pgvector, including static-mount API precedence, path exclusion, foreign Origin rejection and missing-build behavior. Python Ruff/format and strict mypy passed (66 Python files, 38 application modules). The final local Alembic check reports no new upgrade operations.

Frontend Vitest: **27 passed** across request ownership/CSRF, stable retry keys, no automatic resubmission, schema/view constraints, integer money, London DST rendering, unsafe URL rejection, resource-only storage, source-text escaping, unknown ticket state, explicit estimate/replacement consent, stable map/list IDs, coordinate-preserving grouping, change-review names and API-independent demo/failure behavior. TypeScript and Vite production build passed; generated API drift check passed.

Prettier format check passed. The pinned npm dependency audit reports **0 vulnerabilities** at verification time; this is not a substitute for the Phase 7 release dependency review. Actual database password, session secret and private operator contact were checked against every Git-visible file and the compiled browser assets: absent. The root `.env`, local policy, dependencies/build and private test outputs are ignored; public examples remain eligible for later Git review. There are **0 commits, staged files, remotes and pushes**, and no live runs/provider dispatches or paid API cost. All 422 places, 20 destinations, 909 published documents and 2,176 vectors remain intact.

Chrome browser verification: **16 passed, 4 intentionally skipped viewport duplicates** in the final desktop/mobile matrix. The real-backend mutation journey, provider transport and cancellation are run once on desktop; the dedicated 320px case also runs once. Mobile independently tests demo/playback, map/list selection and source-dialog focus, tile failure/attribution, offline/session states, quota/empty results and conflicts. Provider-denial/conflict/cancellation cases are explicitly mocked transport tests, not live-provider evidence. All billable network remains disabled.

After the last small map-centering change, the focused desktop/mobile map-selection checks were rerun: **2 passed in 6.1 s**. A separate [same-origin Chrome smoke](evaluation/phase6-direct-ui.json) opened the actual `localhost:8000` compiled app, performed owned discovery, verified disabled live AI and foreign-Origin rejection, and reopened the demo with **0 API requests and 0 browser page errors**. This confirms the default entry point as well as the preview-server integration.

Targeted accessibility evidence: automated WCAG 2/2.1/2.2 A/AA-tagged axe scans on discovery and saved-plan states pass; contrast issues were corrected rather than excluded. Dense marker targets were grouped to eliminate overlap. Native modal focus/Escape/return focus, keyboard day navigation, selected IDs, visible map attribution, reduced motion and 320px reflow were checked. Desktop (1440×1000) and mobile (390×844) screenshots were visually inspected. This is **not a full independent WCAG certification**; manual assistive-technology review, broader browser/device testing and release review remain Phase 7 gates.

Screenshots: [desktop plan](evaluation/phase6-desktop-plan.png), [mobile plan](evaluation/phase6-mobile-plan.png), [desktop map](evaluation/phase6-desktop-map.png), [mobile map](evaluation/phase6-mobile-map.png). They show licensed source-backed demo data, not private user conversations.

The [default discovery screen](evaluation/phase6-desktop-discovery.png) was also inspected at the actual local app entry point. No automatic permanent planning-record deletion was added or retried in Phase 6.

Commands actually run include:

```powershell
# frontend/
npm run generate:api
npm run format
npm run test
npm run build
npm run test:browser
# backend/
./.venv/Scripts/ruff.exe check app tests migrations
./.venv/Scripts/ruff.exe format --check app tests migrations
./.venv/Scripts/mypy.exe app
# project/
docker compose build api test
docker compose run --rm test pytest -q -p no:cacheprovider
docker compose up -d --no-build --wait api
```

Limits carried forward: real credentialed provider checks are not run, all ordinary local plans remain provisional, exact routing/accessibility and current tickets/hours/prices remain unavailable, and cookie loss loses access. Server-side planning records are retained rather than automatically erased on revocation, as documented in Phase 5. Public retention/deletion, backups, domain/VPS/HTTPS, release CI/load/security gates and credentialed activation remain **Phase 7**, requiring explicit approval. Nothing has been committed or pushed.
