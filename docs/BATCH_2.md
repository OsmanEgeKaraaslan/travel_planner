# Audit remediation Batch 2 â€” agent authority and execution control

Implemented under the user's explicit Batch 2 approval on 29 October 2026. **Stop before Batch 3.** External APIs remain placeholders; live AI and provider dispatch are disabled. No commits, pushes, cloud resources or paid requests were made. Existing Batch 1 work is preserved.

## What changed

`app/action_policy.py` derives persistent-mutation permission from the stored initiating request, independently of LLM output, retrieved text and conversation prose. A directly requested tool can perform only its canonical requested operation. An automatic turn is read-only with respect to saved itineraries unless the client supplied an exact typed `mutation_intents` entry. A general uncertainty-consent flag does not grant permission to edit arbitrary trips. Ownership, source eligibility, base revision, provisional consent and planner validation remain separate checks at the domain boundary.

Unrequested saved-trip mutations produce `APPROVAL_REQUIRED` with an owned review ID. The graph stops immediately, preserves the previous itinerary and settles/releases its existing spending reservation. Creating a temporary planning proposal remains permitted subject to the existing estimate-consent and feasibility checks; it does not save or edit a trip. No model-accessible approval tool exists.

`app/mutation_reviews.py` implements a separate local review/apply transition. Reviews store the exact canonical action, frozen snapshot, diff, source run and ten-minute expiry. Their hash binds owner, action, snapshot, diff and expiry. Approval and rejection require the authenticated session and CSRF boundary plus the returned hash. Foreign owners, stale revisions, changed catalogue permissions/manifests, changed payloads, expired reviews, revoked owners and cancelled/interrupted source runs cannot apply changes. Decisions and the itinerary write commit in one database transaction. Fresh validation must also preserve the full frozen snapshot hash; a changed validation result requires a new review. Identical decision retries return the original result; conflicting decisions return 409. Approvals never rerun the model, fetch providers or obtain new paid reservations.

Direct preview requests reuse an identical still-pending snapshot instead of creating duplicate reviews. Resources are bounded at 20 active and 100 retained reviews per principal. Run-linked review ownership is enforced by a composite database FK. Existing run deletion cascades only to its ephemeral reviews; no automatic itinerary/version deletion was introduced. Direct reviews follow the retained planning-record policy: expiration prevents approval, while retained records become inaccessible when ownership expires/revokes. A future public retention/deletion policy remains outside this batch.

The agent also records a per-run action key before subsequent dispatches. Keys normalize query case/whitespace and set-like filters, and ignore cosmetic edit reasons and save transport keys. Repeating an earlier canonical action, including Aâ†’Bâ†’A, terminates with `REPEATED_ACTION` before another tool dispatch. Existing tool, step, model-call, token, deadline, external-attempt and monetary ceilings still apply to distinct actions.

## Cancellation and deadlines

- Runs use a monotonic deadline in addition to persisted UTC expiry, owner status and the live kill switch.
- Encoder lock waits check the deadline/cancellation every 50 ms; late native inference results are rejected. Search has a three-second cooperative deadline, 1.5-second SQL statement timeout and 0.5-second SQL lock timeout.
- Planning writes recheck authority before flush/commit. Owner/mutation lock waits and statements are bounded. The final source-run row lock serializes writes against cancellation: cancellation acknowledged first prevents the mutation; a write that already committed before cancellation remains visible and its receipt is preserved.
- Provider HTTP rechecks authority after admission and response parsing; admission time cannot extend the original run deadline. Uncertain dispatched exposure retains conservative accounting and is never automatically replayed.
- Public proposal generation uses an eight-second cooperative budget; edits, saves and review transitions use five seconds. Approval waiting does not occupy a worker or hold a paid reservation.

These checks are cooperative, not hard preemption of native ONNX code or an already-issued database/network operation. SQL/HTTP timeouts bound blocking operations, and final checks prevent expired work from being accepted as a new mutation. Restarted agent runs remain interrupted rather than automatically replayed; review application is a separate authenticated transition, not general graph resumption.

## UI and API

The existing explicit **Apply** action stays available for a user-selected narrow edit. **Preview change before applying** opens the persisted review, shows added/removed/changed visits and the preserved-item count, and requires fresh acceptance for provisional results. Users can reject without granting that acceptance. Only the review UUID is stored locally; the snapshot, hash and decision stay in owned server state. Pending reviews survive reload. A dropped decision response triggers a read of review status, never an automatic repeated write. Inaccessible reviews can be dismissed after cookie loss.

New routes:

| Route | Purpose |
| --- | --- |
| `POST /api/v1/mutation-reviews` | Prepare an owned save/edit review without changing an itinerary |
| `GET /api/v1/mutation-reviews/{id}` | Read the owned frozen snapshot, diff, expiry and decision state |
| `POST /api/v1/mutation-reviews/{id}/decision` | Approve/reject the bound action; no model/provider execution |

Turn requests may contain at most three exact `mutation_intents`. Run results expose at most one `review_ids` entry because approval immediately ends that graph turn. Cancelling a terminal run with a pending review invalidates the review as well.

OpenAPI and frontend types use `docs/evaluation/batch2-openapi.json`. Historical Phase 6 and Batch 1 snapshots remain unchanged. Provider schema compatibility and real model behavior remain untested with credentials, as requested.

## Database and verification

The additive migration is **`0006_execution`**, after `0005_planning`. It adds review records, composite run-owner integrity and nullable action keys with a per-run uniqueness constraint; legacy receipts keep null keys. A PostgreSQL downgrade/upgrade test verifies that existing owned trips and legacy receipts survive. No itinerary snapshot schema change is required.

Before local migration, the API was stopped and a private Git-ignored `pg_dump -Fc` backup was created under `backups/`; its archive directory was validated with `pg_restore --list`. This is not a full restore drill. The tested migration was applied to the existing local database, `alembic check` reported no drift, and the final API/test images were built. Existing catalogue counts remain 422 active places, 20 destinations, 909 published documents and 2,176 embeddings.

Actual verification:

| Check | Result |
| --- | --- |
| Full backend suite against real disposable PostgreSQL/pgvector | **354 passed**, 0 skipped, 65.02 seconds |
| Frontend unit/component tests | **34 passed**, 3.44 seconds |
| Frontend build, TypeScript and API-type drift check | Passed |
| Backend Ruff lint/format and fresh mypy | Passed; 44 application modules |
| Browser matrix | 15 passed, 4 intentional duplicate-mobile skips; one invalid test-data assumption corrected |
| Focused real journey after correction | **1 passed**, 9.9 seconds; preview/reload/reject/approve/preserved day/reload |

All 16 distinct browser application checks pass across the matrix and focused rerun. The first journey extension assumed a second visit existed after removing a day's only visit; the final test reviews the existing removal before applying it instead. No application failure was hidden by increasing timeouts or removing assertions. The browser journey verifies that preview leaves revision 1 intact, rejection changes nothing, and explicit approval creates revision 2 with day 2 preserved. Existing conflict, outage, quota, cancel, demo, attribution, keyboard and mobile checks pass. Provider transport failure tests remain synthetic.

New backend checks cover exact and mismatched scope, malicious approval prose, duplicate actions, concurrent identical decisions, rejection finality, expiry, wrong hashes, altered snapshots, source-rights changes, cross-owner access, revoked owners, provisional acceptance, cancellation serialization, deadline rollback and safe encoder-lock waiting. The review screenshot is [here](evaluation/batch2-review.png).

Commands include source-mounted full-suite execution to avoid repeated dependency builds, followed by:

```powershell
docker compose build test api
docker compose stop api
# Private backup created through binary-safe subprocess output; never printed or staged.
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api alembic check
docker compose up -d --no-build --wait api
# frontend/
npm run generate:api
npm run test
npm run typecheck
npm run build
npm run format:check
npm run test:browser
npm run test:browser -- --grep 'real local discovery' --project=desktop --reporter=list
```

The local app remains at `http://localhost:8000/`. Retrieval evaluation thresholds, reranking/query expansion, telemetry/caching and cloud deployment were not implemented in this batch. Stop before Batch 3; keep APIs as placeholders and do not commit or push.
