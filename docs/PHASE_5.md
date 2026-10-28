# Phase 5 — deterministic London planning

Implemented under the user's explicit Phase 5 approval. External APIs remain placeholders, live execution stays disabled, and Phase 6 frontend/maps is not started. No commit or push is authorized.

## What works

- A backend vertical slice retrieves permitted London candidates, generates a 1–5-day proposal, reports uncertainty, saves an explicitly accepted proposal, makes a narrow edit and reloads any immutable revision.
- HTTP requests accept constraints and catalogue IDs, never client/model-authored snapshots, route matrices, hours or admission prices. London is identified by the ingested Wikidata Q84 scope. Other destinations remain discovery-only. Automatic retrieval uses the existing 20-result search bound; explicit catalogue IDs can supply up to 30 candidates.
- Domain modules separate typed contracts, timezone/hour normalization, bounded insertion/local swaps, independent final validation and persistence from HTTP/agent orchestration. One graph and one database remain the architecture.
- Defaults are 09:00–18:00 local daily windows, 8 km connecting walking/day, 2 km continuous walking/leg, normal pace, a 45-minute meal block between 12:30 and 14:00, and a 10-minute entry buffer. All are visible and editable. The same daily window and optional hotel start/return apply to each day. Dates, exclusions, appointments, locks, walking and budget ceilings are hard constraints. Relevance/diversity are soft preferences.
- Estimated walking is **opt-in** (`allow_estimated_walking=true`). It uses 1.3 × haversine, 4 km/h and a 15% time buffer plus five minutes for each nonzero leg. Every such leg is estimated, geometry is null, and the plan stays provisional. Rivers, closed paths and accessibility can invalidate the heuristic. Driving/transit have no heuristic fallback.
- Verified dated intervals, overnight spillover, last entry, closures, holidays, whole-visit duration, travel, meals, exclusions, appointments, duplicates, per-leg/day walking, day/global GBP budgets and eight-adult bounds are checked deterministically. Ambiguous/nonexistent London DST times require clarification. Weekly provider hours never prove date/holiday opening. Unknown is never free or open.
- Meal blocks are unbooked time, not fabricated restaurants. Their explicit allowance is the total party allowance/day; admission values are per adult and multiplied by the party size. Category/pace duration defaults and unknown venue walking are disclosed. No accessibility guarantee, inventory or booking is provided.
- Replace/remove retain unrelated visit IDs and exact fields/times; reorder can shift unlocked visits only on the selected day. Locks/fixed appointments remain exact. Other days remain normalized-field identical. The changed day and global constraints are revalidated; a failed edit leaves the saved version intact. Reordering must name every visit on that day exactly once.

## Evidence and optional provider seam

Production local planning uses cultural facts from the existing ingested catalogue, preserving source IDs, revisions, licences and attribution in `sources`. Current hours and prices remain unknown. Accordingly, ordinary real-catalogue plans are provisional, not claims of verified future access. Strict date-specific-hours requests can produce no visits; strict verified budgets or accessibility requests require clarification when inputs are missing.

Provider calls never occur inside optimization. The agent can consume its own prior metered route/visiting receipts, with exact coordinate matching, directional matrix semantics and a conservative parser for simple weekly `Mo-Fr HH:MM-HH:MM`/`off` rules. Complex/conflicting schedules stay unknown. The existing two-call route budget and eight-point request bounds remain. A separate operator policy field, `durable_itinerary_storage_permitted`, defaults to false: the ordinary seven-day tool-cache permission does **not** authorize copying provider data into durable itinerary versions. Using that seam requires an explicit durable-storage/attribution/privacy review and credentialed tests. No real provider has been enabled or tested in Phase 5.

For `task=auto`, estimate/save consent is read from the stored user turn's `allow_estimated_walking` and `accept_provisional` flags. Model-generated tool arguments cannot grant that consent. Explicit local API/tool tasks contain the user's structured request directly.

## API and persistence

All planning resources require the existing session cookie; writes require matching Origin and CSRF. The API uses existing network rate admission and two planning execution slots. Ownership and active principal status are checked again in database transactions. Resource caps are 50 unexpired proposals, 30 trips/principal and 100 revisions/trip.

| Endpoint | Behavior |
| --- | --- |
| `POST /api/v1/itinerary-proposals` | `GenerateRequest` → owned 24-hour proposal and full snapshot/report |
| `GET /api/v1/itinerary-proposals/{id}` | Inspect an owned, unexpired proposal |
| `POST /api/v1/itineraries` | Save a server proposal, with idempotency key and explicit provisional acceptance |
| `GET /api/v1/itineraries/{id}?revision=N` | Latest or historical owned revision |
| `POST /api/v1/itineraries/{id}/edits` | Typed edit with `base_revision` and `Idempotency-Key` header |

`generate_or_optimize_itinerary`, `load_itinerary` and `save_itinerary` are now local agent tools. The first uses `{action:"create",create:GenerateRequest}` or `{action:"edit",itinerary_id,edit:EditRequest}`. Load accepts an optional one-based `day` (default 1) to expose stable edit IDs without overflowing model context. Receipts contain a focused summary and owned full-details URL; the HTTP response retains full facts, route evidence and validation details.

Migration `0005_planning` adds `plan_proposals`, `itineraries` and `itinerary_versions`, marks London planning-supported, and adds an update-rejecting trigger for immutable versions. Owner-scoped save keys and a principal/trip row lock serialize saves and optimistic edits. Two edits against the same revision yield one success and one `409 REVISION_CONFLICT`. Key reuse with different input yields `409 IDEMPOTENCY_CONFLICT`. No arbitrary JSON patch is accepted.

Expired/revoked sessions cannot access their plans. **New automatic permanent deletion of planning records was not added:** automatic approval review rejected that retention change. Expiry prevents proposal use; it does not erase stored rows. Existing Phase 4 run/checkpoint retention continues. Export/deletion and final planning retention require a deliberate policy before public release. Provider-derived durable facts stay gated as described above.

## Try it locally

Open `http://localhost:8000/docs`. Create/reuse a session with `POST /api/v1/sessions` using `Origin: http://localhost:8000`; keep its cookie and `csrf_token`. Supply that Origin and `X-CSRF-Token` on subsequent writes. Search destinations for London to obtain its UUID (not the text `Q84`), then submit:

```json
{
  "constraints": {
    "destination_id": "<London UUID returned by search>",
    "date_from": "2027-05-03",
    "days": 2,
    "allow_estimated_walking": true
  },
  "query": "museum history"
}
```

Inspect the proposal's report. Saving requires `{proposal_id,idempotency_key,accept_provisional:true}` for an ordinary local plan. Use returned day/item IDs for edits. Save/reload remains owned by that browser session; clearing the cookie removes that browser's access. There is no account-recovery UI yet.

For writes, use an API client that can set `X-CSRF-Token`; Swagger shows the schemas but does not expose the existing CSRF middleware header as an input field. A PowerShell console can retain its own session and try the complete create/save/read flow without keys:

```powershell
$base = 'http://localhost:8000'
$web = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
$headers = @{ Origin = $base }
$identity = Invoke-RestMethod "$base/api/v1/sessions" -Method Post -Headers $headers -WebSession $web
$headers['X-CSRF-Token'] = $identity.csrf_token
$cities = Invoke-RestMethod "$base/api/v1/search/destinations" -Method Post -Headers $headers -ContentType 'application/json' -Body '{"query":"London"}'
$london = $cities.results | Where-Object wikidata_id -EQ 'Q84' | Select-Object -First 1
$body = @{ constraints = @{ destination_id = $london.id; date_from = (Get-Date).AddDays(7).ToString('yyyy-MM-dd'); days = 2; allow_estimated_walking = $true }; query = 'museum history' } | ConvertTo-Json -Depth 6
$proposal = Invoke-RestMethod "$base/api/v1/itinerary-proposals" -Method Post -Headers $headers -WebSession $web -ContentType 'application/json' -Body $body
$proposal.snapshot.report
# Continue only after accepting the report's provisional/unknown facts:
$save = @{ proposal_id = $proposal.id; idempotency_key = [guid]::NewGuid().ToString('N'); accept_provisional = $true } | ConvertTo-Json
$trip = Invoke-RestMethod "$base/api/v1/itineraries" -Method Post -Headers $headers -WebSession $web -ContentType 'application/json' -Body $save
Invoke-RestMethod "$base/api/v1/itineraries/$($trip.id)" -WebSession $web
```

Keep that console's `$web` session for later reads/edits. The examples are local-only and perform no provider calls or purchases.

`GET /api/v1/demo/scenarios` serves only saved source-backed artifacts. The new two-day plan and one-visit removal example preserve day two exactly, use visibly estimated/unknown facts, and have no live execution path. They are examples for fixed dates, not current visiting advice. Generate artifacts only from the ingested catalogue:

```powershell
docker compose run --rm -v ./backend/data/demo:/demo api python -m app.agent_ops generate-demo --model-dir /models/bge-small --output /demo/scenarios.json
```

## Verification

The versioned test fixture inventory is `tests/test_planning.py::CASES`: 30 named synthetic boundary scenarios, checked against explicit expectations and a separate raw-interval/cost/walking oracle. Sixty seeded randomized property cases verify no overlaps, duplicate visits, hard budget overruns or walking-cap overruns. Additional tests cover DST, overnight/holiday override, receipt normalization, source provenance, narrow edits/locks, immutable revisions, stale writes, owner FK/isolation, idempotency, CSRF, model consent and a complete HTTP slice. Synthetic facts are never loaded into production.

Actual verification on 26 October 2026:

| Check | Actual result |
| --- | --- |
| Full final-image backend pytest, disposable PostgreSQL/pgvector | **277 passed, 0 skipped, 45.71 s**; null/wrong base revisions explicitly rejected |
| Current-revision/missing-vector readiness test, after tightening its mock | **1 passed, 0.86 s** |
| Ruff lint and format check | Passed; **65 files** formatted |
| Strict mypy | Passed; **38 application modules** |
| Five 30-candidate/five-day synthetic planner measurements | **4.002866–4.006294 s**, no hard violations; **23 visits** retained in each bounded result |
| Actual localhost HTTP vertical slice | Passed; two-day proposal took **0.549075 s** in this sample; save/replay, edit, historical/latest reload, unrelated-day preservation, 409 conflict and owner/revocation checks passed |
| Local migration and preserved catalogue | `0004_agent` → **`0005_planning`**; **422 places, 20 destinations, 909 documents, 2,176 current/historical vectors** preserved |
| Final local Alembic schema check | **No new upgrade operations detected** |
| Static source-backed artifacts | **5 scenarios**; planning/edit example preserves day two and source manifests |
| Secrets/Git | Actual database password removed from the public example and replaced with a distinct placeholder; private `.env` unchanged. Environment/policy ignored; actual password, session secret and operator contact absent from Git-visible files; **0 commits, 0 staged files, 0 remotes, 0 pushes** |
| Live providers/charges | **0 external calls, 0 provider dispatches, 0 paid API cost**; credentials remain placeholders |

The planner deliberately returns fewer visits at the four-second search cutoff. It does not guarantee every day is filled or globally balance free time. The synthetic timing measurement uses this PC's Docker test container, not a purchased VPS. The HTTP duration is a single functional smoke sample, not a p95 performance claim. The independent test oracle is separate code checking raw instants, dated opening/last-entry intervals, budgets and distances; it is assistant-authored and is not a claim of independent human travel/venue validation.

Commands actually run from the project/backend as applicable:

```powershell
docker compose run --rm -v ./backend/app:/app/app:ro -v ./backend/tests:/app/tests:ro test pytest -q -p no:cacheprovider
docker compose run --rm test pytest -q -p no:cacheprovider
docker compose run --rm --no-deps -v ./backend/app:/app/app:ro -v ./backend/tests:/app/tests:ro test python tests/planning_benchmark.py
docker compose run --rm -v ./backend/tests:/app/tests:ro test pytest -q -p no:cacheprovider tests/test_api.py::test_missing_extension_fails_readiness
./.venv/Scripts/ruff.exe check app tests migrations
./.venv/Scripts/ruff.exe format --check app tests migrations
./.venv/Scripts/mypy.exe app
docker compose build api migrate test
docker compose run --rm migrate
docker compose run --rm migrate alembic check
docker compose run --rm -v ./backend/data/demo:/demo migrate python -m app.agent_ops generate-demo --output /demo/scenarios.json
docker compose up -d --no-build --wait api
```

The localhost smoke and private-value audit were run by local verification scripts outside the project; only sanitized aggregate evidence and the public OpenAPI schema are exported. During this unpublished local iteration, the revision-chain CHECK was tightened to explicitly reject null base revisions; the already-created development check was aligned transactionally without changing/deleting any saved records. New databases receive the final check directly from migration 0005. The final image suite and local schema check passed afterward. See [aggregate verification](evaluation/phase5-verification.json), [HTTP smoke](evaluation/phase5-http-smoke.json) and [public OpenAPI](evaluation/phase5-openapi.json). Static demo data is mounted read-only into the local API. No live-provider or frontend acceptance is claimed. Phase 6 has not started.
