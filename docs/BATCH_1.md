# Audit remediation Batch 1 — contracts and validation

Date: 29 October 2026. Scope explicitly approved by the user. **Batch 1 is implemented and verified:** 324 backend tests passed against real PostgreSQL, and all 16 distinct browser checks passed across the matrix and one targeted rerun. The earlier storage blocker and five integration failures are resolved. Stop before Batch 2. No commits, pushes, cloud provisioning, provider activation or production database migration were performed. See the sanitized [verification report](evaluation/batch1-verification.json).

## Changes

- Consent and uncertainty-policy flags require JSON booleans in turns, trip constraints, saves and edits. Counts, money, revision references and result indices reject strings, floats and booleans. Result indices are constrained to 0–11. Coordinates/radii reject booleans, numeric strings and non-finite values while preserving integer JSON coordinates. UUID, date and time parsing remains compatible with ordinary frontend requests.
- `app/tool_registry.py` holds the shared input schemas for all 11 tools. Model action schemas derive from those contracts, including nested planning fields, bounds, enums and forbidden extra fields. Shared JSON Schema definitions are compacted without removing validation constraints; a regression test expands every reference and compares every generated tool argument schema with its source contract. Unsupported provider-backed tools are omitted from advertised schemas. The dispatcher still independently validates every tool invocation.
- `ToolChoice` validates and canonicalizes nested arguments before execution. The handwritten contract list in the model instruction was removed; `finish` also derives from its Pydantic contract.
- Discriminated receipts validate search, place details, web leads and route payloads at dispatch and public run response boundaries. Invalid payloads become `INVALID_TOOL_RESULT` with null data before persistence. Search kind must match its tool; route references must address supplied points, and numeric route facts reject invalid/negative/non-finite/coerced values. `from` remains the serialized route-field name. Unknown values stay distinct from zero.
- Visiting information, tickets, restaurant suggestions and planning/load/save summary payloads remain explicitly generic `LegacyReceipt` variants. They cannot act as a fallback for a malformed typed receipt. Their complete migration is outside this incremental batch; this report does not claim every output is now strictly typed.
- The public place-details endpoint now describes typed data. Frontend discovery narrows generated receipt types instead of casting a generic payload. Place details use generated types and missing detail payloads produce an explicit error.
- `python -m app.export_openapi --output ../docs/evaluation/batch1-openapi.json` exports the current public schema without database connections, startup jobs or real credentials. Frontend generation/drift checks use this snapshot. Historical Phase 6 snapshots are preserved.

## Accounting decision

Complete generated schemas consume more input than the old free-form argument object. Requests count the entire compact JSON body, including schemas, plus the existing conservative framing allowance. The per-call input upper bound is now 16,000 rather than 8,000; **the aggregate 24,000 input/6,000 output run ceilings, four-model-call limit, monetary reservations and spending caps remain unchanged**. Every request must additionally fit its existing per-call monetary reservation before dispatch. Otherwise it returns `BUDGET_DENIED` without HTTP traffic. Long/multi-tool runs can reach the existing aggregate ceiling sooner; no guarantee of four successful model calls is made. Provider schema compatibility still needs separately authorized credentialed testing.

The synthetic provider fixture uses an explicit artificial input rate of 100,000 micro-USD/million tokens so schema-bearing requests fit its unchanged 3,000-micro call reservation. This changes no real provider policy or price. Graph/tool count limits are tested independently using a scripted model with bounded token usage; a separate mock-HTTP test still checks metering and validated selection.

## Verification actually completed

| Check | Result |
| --- | --- |
| Final full backend suite, clean image and disposable PostgreSQL/pgvector | **324 passed, 0 failed, 0 skipped**, 54.97 seconds |
| Non-integration backend suite | **187 passed, 2 skipped, 135 deselected**, 21.73 seconds |
| Final focused contract suite | **43 passed, 2 integration cases deselected** |
| Frontend Vitest | **29 passed**, 3.51 seconds |
| Frontend TypeScript | Passed |
| Frontend production build and API type drift | Passed |
| Backend Ruff lint/format | Passed; 69 Python files formatted |
| Backend mypy, fresh non-incremental analysis | Passed; 40 source modules |
| Frontend Prettier | Passed |
| API-independent Chrome checks after disk-space cleanup | **9 passed, 1 intentional viewport duplicate skipped**, 14.8 seconds |
| Final complete Chrome matrix and targeted rerun | **16 distinct checks passed; 4 intentional viewport duplicates skipped**; matrix 15 passed/1 Chrome-startup failure, targeted rerun 1 passed |
| Actual local HTTP and schema | Root 200; running OpenAPI exactly equals backend source and saved snapshot; search hybrid; live AI false |
| Source OpenAPI versus saved snapshot | Exact equality |
| Private configuration scan | Known local database/session/operator values absent from Git-visible files and built frontend |
| Git boundaries | No staged files; `.env`, `.local` and built frontend remain ignored; no commit/push performed |

The two earlier local-suite skips required the real PostgreSQL fixture; the final full run includes them and all 135 integration-marked cases, with no skips. No credentialed provider test or paid call was made. `ALLOW_LIVE` in the local environment remains false. No `.env` values were printed or changed.

Commands completed include:

```powershell
# backend/
./.venv/Scripts/ruff.exe check app tests migrations
./.venv/Scripts/ruff.exe format --check app tests migrations
./.venv/Scripts/mypy.exe --no-incremental --cache-dir=nul app
./.venv/Scripts/python.exe -m pytest -q -m 'not integration' --basetemp ../.local/batch1-regression-tests -p no:cacheprovider
./.venv/Scripts/python.exe -m app.export_openapi --output ../docs/evaluation/batch1-openapi.json
# frontend/
npm run generate:api
npm run typecheck
npm run test
npm run build
npm run format:check
```

## Resolved verification issue — historical sequence

Docker Desktop initially was unavailable and was started in the background. An intermediate image ran a focused integration selection: **44 passed, 5 failed**. Those failures exposed schema/accounting interactions; the final source subsequently adds capability-specific schema selection, the documented synthetic pricing adjustment and an isolated graph-limit test. These changes have **not yet been rerun against PostgreSQL** and are not claimed to fix the integration failures conclusively.

Building the final image then failed with Docker's metadata database reported as a **read-only filesystem**; storage inspection also returned snapshotter **input/output errors**. Windows reported **0 bytes free on C:**, later only a few MB. Image builds were stopped. No broad Docker cleanup, personal-file deletion, image/volume deletion or production-database operation was attempted. The user was asked to free several GB. The frontend build succeeded locally, but Chrome/browser verification was deferred because of critically low disk space and the unavailable final API container.

After space is available and Docker storage is healthy:

1. Run the current source against the isolated Compose test database, including the new HTTP rejection and malformed-result persistence tests. Existing images may be used with read-only source/test bind mounts to avoid another dependency build during diagnosis.
2. Fix any actual failures; do not count the earlier intermediate run as final verification.
3. Build the final API once, run the local application with placeholders, and verify source details plus discovery → proposal → save → edit/reload in the browser.
4. Confirm ordinary JSON booleans/dates/UUIDs work, malformed bodies return 422, saved revisions remain readable and private values stay excluded. No schema migration is expected.
5. Update this report with actual results before signing off Batch 1. Stop before Batch 2 and any cloud provisioning.

### Retry after the user freed disk space

The user asked to retry after freeing space. Windows now reports approximately 3.7–3.9 GB free. The API-independent desktop/mobile Chrome selection passed: saved demo and edit playback, source-drawer focus/map selection, tile-outage attribution, API outage/session fallback and 320px layout. Command: `npm run test:browser -- --grep 'static demo and edit|map selection, source|tile outage|server outage|320px' --reporter=list`. New map evidence is stored as `evaluation/batch1-desktop-map.png` and `evaluation/batch1-mobile-map.png`; historical Phase 6 images were restored byte-for-byte after the test runner overwrote them.

Docker remained unresponsive. A normal Desktop restart stalled in `stopping`; its dedicated `docker-desktop` WSL VM was terminated, then the verified Docker Desktop processes were restarted. No images, volumes or VHD files were deleted or reset. Docker then returned `Docker Desktop is unable to start`. Its startup log reports that the data disk's filesystem is not detected and an attempted initialization is refused because the device is in use. Read-only `lsblk -f` inspection shows no recognized filesystem on the attached data device. The existing `C:\Users\osman\AppData\Local\Docker\wsl\disk\docker_data.vhdx` remains present (17,574,133,760 bytes). This is evidence of a Docker/WSL data-disk startup problem, not proof of permanent data loss.

Further automated restarts/repair attempts were stopped. Final PostgreSQL tests, the complete API-backed browser journey and the final API-image build remain blocked. The earlier five integration failures have not been conclusively cleared. Restarting Windows is a reasonable next diagnostic step to clear stale WSL/device state; if startup still fails, preserve the existing VHD to a safe location before any disk repair or reset. A repair, reformat or factory reset is outside this batch's authorization. See Docker's [whole-VM backup guidance](https://docs.docker.com/desktop/settings-and-maintenance/backup-and-restore/) and Microsoft's [WSL disk recovery guidance](https://learn.microsoft.com/en-us/windows/wsl/disk-space).

### Final retry after Windows restart — resolved

The user's Windows restart restored Docker engine access. An initial attempt to reuse the old test image stopped before pytest collection because a dependency contained null bytes. Clean `test` and `api` images were rebuilt with `docker compose build --no-cache test api`; the pinned lockfile and database volumes were preserved. No factory reset, disk formatting, filesystem repair or volume deletion was performed.

`docker compose --profile test run --rm --pull never test pytest -q -p no:cacheprovider` passed **all 324 tests in 54.97 seconds**, including the five previously failing integration cases, strict HTTP input rejection, malformed-output persistence, concurrency/accounting, schemas and migrations in the disposable test database.

`docker compose up -d --no-build --wait api` started the final local image. The complete `npm run test:browser` matrix passed 15 tests and intentionally skipped four duplicate mobile cases. Its remaining desktop journey did not reach application code because Chrome closed while launching. A focused rerun (`npm run test:browser -- --grep 'real local discovery' --project=desktop --reporter=list`) then passed in 8.5 seconds. All **16 distinct application checks** therefore pass; the browser-launch failure is disclosed rather than reported as a clean single matrix run. The real journey covers discovery, source details, proposal generation, explicit provisional acceptance, saving, narrow removal, unaffected-day preservation and reload. Other provider/conflict/cancellation transport cases remain explicitly synthetic.

Read-only final checks confirm the existing catalogue remains at 422 active places, 20 active destinations, 909 published documents and 2,176 embeddings; production schema remains `0005_planning`. Production live-run and dispatch counts are zero. The actual `http://localhost:8000/` serves the built app; running OpenAPI, backend-generated schema and the saved Batch 1 snapshot are equal. The API reports hybrid search with live AI disabled. The private-value scan and Git exclusions pass, with no staged files. About 4.8 GB remained free on C: after the rebuild/tests. The local app is left running; remaining batches and cloud deployment have not started.
