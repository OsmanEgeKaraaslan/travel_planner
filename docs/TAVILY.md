# Tavily web search and CI fixes (23 November 2026)

## Tavily as a selectable web search backend

`web_search` can now use Tavily instead of Brave. The backend is an operator setting, not a model or client parameter:

```dotenv
WEB_SEARCH_PROVIDER=tavily   # or brave (default)
TAVILY_API_KEY=...
```

Like `LLM_PROVIDER`, the unselected provider is never available or called, even when its key and policy exist. Tavily also needs its own entry in the ignored provider policy (`tavily`, `credits_per_call: 1`); without a ready policy the tool stays `unsupported`.

Request (`POST https://api.tavily.com/search`, `Authorization: Bearer <key>`): the query, `max_results` 1–5, `search_depth: basic` (one credit), `safe_search: true`, and no answer, raw content or images. When a place's official links are known they are sent as `include_domains`, and results outside those hosts are still dropped locally. The existing metered gateway applies unchanged: fixed endpoint allowlist, no redirects or proxies, deadlines, size limits, quotas, budgets and dispatch-before-send records. HTTP 432/433 (plan or pay-as-you-go limit reached) map to `PROVIDER_DENIED`.

Results are handled exactly as Brave leads: only safe HTTPS URLs are kept, titles and snippets are discarded, and every lead has evidence `unknown`. `WebLead.provider` is now `"brave" | "tavily"`; `docs/evaluation/turnstile-openapi.json` and the generated frontend types were updated. The privacy page names Tavily as a possible recipient.

Tests (synthetic replies only): request shape and bearer auth, unsafe URLs and prompt-injection snippets dropped, unselected provider never called, 432/433 mapping. No real Tavily request has been made.

## Local Turnstile bypass

See [Turnstile](TURNSTILE.md#local-development-bypass).

## First real Gemini request: schema fix

The first credentialed Gemini call returned HTTP 400: *the specified schema produces a constraint that has too many states for serving*. Probing each declaration showed only `generate_or_optimize_itinerary` failed alone, and the full set failed together until string formats, string lengths, patterns and array lengths were all withheld. `gemini_schema()` in `backend/app/gemini_model.py` now removes exactly those keywords from model-visible declarations. Types, enums, required fields, numeric bounds and `additionalProperties: false` remain; every returned argument is still validated against the full Pydantic contract before a tool runs. After the fix a real request selected `search_places` with valid arguments (about 3,100 prompt tokens). This replaces the earlier GEMINI.md statement that declarations retain every validation constraint.

## Gemini run input bound

The second real run stopped with `TOKEN_LIMIT` after one tool call. Input bounds count request bytes as tokens; each Gemini call declares every tool schema, so a call is bounded at about 11,000–14,000 while Google reported about 3,000 tokens. The shared 24,000 run bound therefore left no room for a second decision, although the documented design allows four. `RUN_INPUT_BOUND` in `backend/app/agent.py` is now 64,000 for Gemini (four calls at the 16,000 per-call cap) and unchanged at 24,000 for Mistral; `Counters.input_token_upper_bound` allows up to 64,000 (OpenAPI snapshot and frontend types regenerated). Per-call bounds, the byte-based estimate, per-call money reservations and the $0.10 run, $1/day and $10/month caps are unchanged. This departs from GEMINI.md's "24,000 input per run" ceiling. A regression test (two tools, then finish) fails with `TOKEN_LIMIT` under the old bound and passes now.

## Making live planning work end to end

Real runs after the fixes above exposed further issues; each was reproduced, fixed and covered by a test.

- **Per-call bound.** With every provider configured the tool schemas alone are ~14,000 bytes, so tool results pushed calls over the 16,000 per-call bound. `CALL_INPUT_BOUND` (`agent_policy.py`) is now 32,000 for Gemini (8,000 for Mistral) and the Gemini run bound 128,000. Policy readiness uses the same constant, so the Gemini `maximum_cost_micro` must cover 32,000 input bytes (16,020 micro-USD at $0.30/$2.50 per million; the local policy was updated). Four calls reserve at most ~$0.064, under the unchanged $0.10 run cap.
- **Dates and context.** The model invented a 2024 trip date. Each call now carries a server-built `server_context` observation: today's date, the London destination id and a read-only mirror of the user's consent flags. It grants nothing; the tool layer still rejects estimated walking or provisional saves without the stored request consent.
- **Vocabulary.** Retrieval is deliberately strict, so slang such as "insta" or "scenic views" matches nothing. The instruction lists the catalogue categories and asks the model to search with them.
- **Broader candidates.** `interest_terms()` (`planning_service.py`) searches the whole query and up to four listed interests ("landmarks, parks and views") separately, merging at most 30 relevance-ranked candidates. One combined query had returned 4 candidates; the split returns 23–26.
- **Deterministic stop.** Gemini regenerated a usable provisional plan until the decision limit. The first newly generated itinerary that schedules a visit now finishes an `auto` run server-side (`plan_has_visits`, no extra model call). Edits are excluded.
- **Consent in the chat UI.** Chat turns always sent `allow_estimated_walking: false`, so plans could not connect stops. With live AI selected, an "Allow estimated walking times between stops" checkbox now sends explicit per-request consent.
- **Showing the plan.** The UI only rendered search receipts from runs. `proposalIdOf()` (`model.ts`) finds a generated proposal and the app opens it in the itinerary view, as a form-built proposal.

Real result for the two-night request (mother dislikes walking, no museums): one model call (~3,400 reported tokens), museums excluded, walking capped by the model at 500 m per leg and 2 km per day, a provisional two-day plan (Vauxhall Gardens; Royal Parks and Hyde Park), shown in the itinerary view in the browser.

Verification: 517 backend tests, 45 frontend tests, typecheck, API drift check, build and the CI browser subset passed. Plans stay provisional: hours, prices and walking times are unverified by design.

## Second round from the user's own runs

The user's real requests still failed; their stored runs showed four separate causes.

- **Unmatched interests gave 0 candidates.** "good food and nice pictures" matched nothing, the plan was empty and the model retried until its limit. When the query and its listed terms find fewer than 12 places, `candidates()` now tops up from each catalogue category (park, monument, historic building, neighbourhood, church, castle, archaeological site, museum; at most 5 each), through the same search filters and skipping `excluded_categories`.
- **The model dropped the user's walking consent.** With the UI box ticked it still sent `allow_estimated_walking: false`, so plans could hold one stop per day. For `auto` runs whose stored request carries consent, the tool layer now sets it on new itineraries. Consent can only come from the request; the model still cannot grant it, and its walking caps still apply.
- **Run view returned HTTP 500.** `ModelUsageSummary` still capped `attempted_input_upper_bound` and `reported_input_tokens` at 64,000, below the new Gemini run bound, so `GET /api/v1/runs/{id}` failed validation and the UI said the capability was unavailable. Both are now 128,000 and a test ties them to `4 × CALL_INPUT_BOUND["gemini"]`.
- **Loop guards shown as errors.** `REPEATED_ACTION` and `LLM_LIMIT` remain recorded (Batch 2 contract unchanged), but when the run already has usable results the UI shows a notice and the results instead of an error (`softStop()` in `model.ts`).

Re-running both of the user's messages: the dated two-night request produced a three-day plan with four places (Hyde Park; St James's Park and the Monument to the Women of World War II; Bishops Park) in one model call; the "food and photo spots" request, entered through the browser UI, opened a provisional plan in the itinerary view without an error. Verification: 520 backend tests, 47 frontend tests, typecheck, API drift check, build and the CI browser subset passed.

## Food near meal breaks, real legs and London public transport

**Server refinement** (`backend/app/refinement.py`, wired in `AgentService.refine`). Once an `auto` run produces an itinerary with a visit, the model is not asked again. The server queues ordinary allowlisted tool calls for the first three days: one `calculate_routes` per day with two or more visits (ORS for walking, TfL for transit), one regeneration from the same constraints and candidates so the route receipts apply, then one `search_restaurants` per day near the visit before the meal break (800 m, three results). Restaurant results carry server metadata `near` (date, day id, anchor place, meal time). The run finishes with the final plan and the food receipts. Validation, permissions, budgets, quotas, receipts and the 12-step / 20-request limits apply unchanged; caps were raised to three route and three restaurant calls, and the ORS budget multiplier to three calls per run.

**TfL transit.** `tfl` is a new provider: fixed template `https://api.tfl.gov.uk/Journey/JourneyResults/{lat,lon}/to/{lat,lon}` filled only with four validated finite WGS84 numbers (anything else, or the template without them, is refused), key as TfL's documented `app_key` query parameter, `journeyPreference=LeastWalking`, local London date/time when a departure is known. One request per consecutive pair; the shortest journey duration becomes a provider-reported leg, distance unknown. A failed pair is omitted (missing is not unreachable). `planning_facts.apply_receipts` accepts TfL legs for transit plans.

**Transit estimate.** This departs from ITINERARY_PLANNING.md ("no analogous default for transit"). With the same explicit per-request consent as estimated walking, a transit leg is estimated as 10 minutes access/wait plus 1.3 × straight-line distance at 15 km/h, labelled `estimated`, so a plan can be built before TfL legs replace it. Without consent transit legs stay unavailable. The UI checkbox now reads "Allow estimated travel times between stops (walking or public transport)", and the model is told to choose transit when the user wants little walking.

**ORS fix.** Live ORS returns per-leg `segments` only when `instructions` is true; the adapter sent false since Phase 4, so every real walking route failed as `BAD_PROVIDER_RESPONSE`. It now requests instructions and still keeps only segment totals.

**TfL licence (read 25 Nov 2026).** TfL's transport data terms are OGL 2.0 with TfL amendments: copying, storing, adapting and use in an application are permitted, commercially or not. Required: the attribution "Powered by TfL Open Data" plus the Ordnance Survey/Geomni statement, TfL branding rules (no roundel use here), at most 500 calls per minute per feed, accurate registration details, and no suggestion of TfL endorsement. TfL legs carry both statements, and the timeline now shows every route provider's attribution under each day (this also fixes the missing ORS/OSM credit).

**Policy (ignored local file).** ORS `durable_itinerary_storage_permitted` was turned on and a `tfl` entry added (also durable), because route receipts are only applied to itineraries from providers that allow it. `TFL_API_KEY` is a placeholder until the owner pastes a key.

**UI.** Food suggestions appear under the selected day of a live-generated proposal ("Food near your meal break", with Geoapify/OSM attribution and the unverified-hours notice). Loop-guard endings (`REPEATED_ACTION`, `LLM_LIMIT`, `INVALID_MODEL_ACTION`) with usable results show a notice, not an error.

**Real checks.** Walking request: one model call, real ORS route, regenerated plan (Hyde Park, Kensington Gardens, Royal Parks), food for both days (e.g. Halepi, Thai Square; Get Stuffed!, Efes). Browser: "good food and photo spots" request opened a plan with the food panel. TfL was not called for real (no key yet). Verification: 527 backend tests (new `test_refinement.py`: route/food choices, transit estimate and consent, TfL receipts, TfL URL/key/missing legs, path validation, food without another model call), 48 frontend tests, typecheck, API drift check, build and the CI browser subset.

## Local live-turn allowance

`LOCAL_LIVE_TURNS` (1–50, development on a loopback origin only, like `TURNSTILE_DISABLED`) replaces the anonymous allowance of 3 live turns per day, lifts the one-live-turn-per-minute rule and uses the invite-level $2/day owner budget. Global $1/day and $10/month budgets, concurrency limits and per-run caps are unchanged. Settings now ignore empty environment values, so Compose can forward an unset variable.

## CI fixes found by running the workflow steps locally

The workflow has not run on GitHub. Every step was run locally with the same tools; two would have failed:

- **Release `operations` image:** `postgresql-client-17=17.11-0+deb13u1` is no longer in the Debian archive (it now has 17.12). The Dockerfile now pins the major version only, because Debian removes superseded point releases.
- **Dependency audit:** `pip-audit` reported CVE-2026-126360 in `opentelemetry-api` 1.45.1. OpenTelemetry API/SDK were raised to 1.45.2 (semantic conventions 0.66b2); no other lock entry changed.

Untracked Playwright agent scaffolding (`frontend/.claude/`, `frontend/.mcp.json`, `frontend/specs/`, the empty `frontend/e2e/seed.spec.ts`) is now in `.gitignore`.

## Verification

| Check | Result |
| --- | --- |
| Secret checks (`scripts/release_checks.py`) | passed, 291 files |
| Deploy script tests with rclone + shell syntax | 16 passed |
| Ruff, format, strict mypy (58 modules) | passed |
| Backend pytest, disposable PostgreSQL | **506 passed** |
| `pip-audit` on locked runtime dependencies | no known vulnerabilities (after the upgrade) |
| `npm audit --audit-level=high` | 0 vulnerabilities |
| Vitest, typecheck, API drift check, build | 43 passed / passed |
| CI browser subset (demo, outage, 320px, Turnstile) | 6 passed, 2 skipped (desktop + mobile) |
| Release `api`, `operations`, `web` images; Caddy validation | built / valid |

Prettier reports Windows CRLF line endings in this working copy; Git converts them to LF on commit (`core.autocrlf=true`), which is what CI checks. Nothing was committed or pushed.
