# Gemini 2.5 Flash support

Implemented under explicit user approval as an additional server-selected model. Keys remain placeholders and `ALLOW_LIVE=false`; no commit, push, Cloudflare/provider activation, cloud provisioning or Batch 6 launch. Mistral remains the default for compatibility. This adds no SDK/dependency and no database migration; schema remains `0006_execution`.

## Selection and inactive configuration

Development `.env` / `.env.example`:

```dotenv
LLM_PROVIDER=mistral
GEMINI_API_KEY=placeholder-not-configured
MISTRAL_API_KEY=placeholder-not-configured
ALLOW_LIVE=false
```

Use `LLM_PROVIDER=gemini` to select Gemini after a server restart. This is an operator setting, not a client request/model-controlled parameter. The exact allowlisted IDs are `gemini-2.5-flash` and `mistral-small-2603`. Both policies/keys may exist, but `ProviderSettings.available/enabled` excludes the unselected model. Only the selected model gets provider credit reservations; there is no automatic paid fallback or retry. Changing provider with an in-flight request is not supported: stop/drain/restart normally; recovery never replays paid calls.

`provider-policy.example.json` adds a Gemini entry with zero quotas/prices, false review flags and expired review. It cannot activate usage. Real activation later requires reviewing the account's model access, privacy/storage rights, quotas, input/output pricing and worst-case per-call price; then configure the ignored local policy, real server-side key, Turnstile, live environment flag and operator DB switch. The reviewed policy must be for exactly `gemini-2.5-flash`, use bounded billing and cover the 16,000-input/1,500-output maximum with the existing 20% pricing margin. No price or cap is silently increased. The model's standard public rates are not automatically copied into a live configuration.

**Account access caveat:** Google's current model page says 2.5 model access is limited to accounts that previously used them. The model is still documented, but a new account may not have access. No key/account was provided, so availability and live generation/schema compatibility have not been tested. The implementation never silently upgrades to another Gemini model if access is denied.

## Native adapter and strict actions

`backend/app/gemini_model.py` uses native REST `generateContent` at a fixed URL allowlisted in `provider_http.py`. The key is sent only in `x-goog-api-key`, never in a URL/query. The existing metered HTTP gateway still enforces deadlines, endpoint restrictions, no redirects/environment proxies, body limits, cancellation, quota/breaker checks, dispatch-before-send recording and conservative settlement.

Model-visible function declarations come from the same Pydantic `SCHEMAS` registry as tool dispatch; `parametersJsonSchema` retains validation constraints and references. Paid tools unavailable under reviewed policy are omitted. Gemini sees individual tool function names plus a typed `finish` declaration; function-calling mode is ANY with an explicit allowlist. The returned function is converted into the same `ToolChoice`/`FinishChoice` types and revalidated. Strict argument validation, initiating-request permissions, ownership, mutation review/approval, cycle detection and source checks remain outside the model.

Generation fixes one candidate, temperature zero, at most 1,500 output tokens and `thinkingBudget=0`/`includeThoughts=false`. No Google Search/Maps grounding, URL context, file service, code execution, automatic function execution or hidden paid tool is enabled. Every decision is reconstructed from the authoritative bounded conversation and structured receipts, not opaque provider conversation IDs/signatures. User message redaction remains the same as Mistral. Conversation/receipt text is untrusted data, with fixed server instructions.

Only exactly one complete STOP candidate containing one allowed function call is accepted. Free text, multiple candidates/calls, malformed/unknown/unavailable functions, coerced consent, unexpected fields, excessive arguments, blocked/truncated responses and injection-shaped arguments fail closed before tool execution. Model prose is not published as travel evidence.

## Accounting and limits

Full request/schema JSON bytes plus framing are included in conservative input bounds; context is pruned and rejected if still oversized. The existing ceilings remain: 16,000 input bound per call, 24,000 input/6,000 output bound per run, at most four model decisions and 20 external gateway attempts, 90-second run deadline, $0.10/run, $1/global day, $10/global month and current owner/network/concurrency quotas. Two configured model policies do not double these limits.

Gemini `usageMetadata` maps prompt plus any reported tool-use input to reported input, and candidate plus thinking tokens to reported output. Thinking tokens are accounted even though thinking was requested off. Cached input receives no optimistic discount. Strict integer/nonnegative counts, consistency of an optional total, cache subset and request upper bounds are checked. Missing/invalid usage stays unknown and charges maximum reserved exposure. Oversized/inconsistent usage raises an accounting anomaly, consumes conservative exposure and disables live execution through the existing gateway. Timeouts/403/429 never trigger retry/fallback; 403/429 also retain the existing kill-switch behavior. A structurally invalid action with otherwise valid reported usage is charged for that reported call and cannot execute a tool.

Privacy-safe telemetry now allowlists only the additional fixed provider/model names. Raw prompts/responses/keys remain excluded. Public capabilities return `llm_provider` and `llm_model`; the live checkbox displays the selected model's friendly name when available. The public request/body schema is unchanged, and generated types still match the preserved Turnstile snapshot. Local discovery/planning/demo remain independent of either model.

## Local and release wiring

Development Compose forwards `LLM_PROVIDER` and the placeholder Gemini key. Production Compose forwards the model selector but fixes the Gemini credential to a placeholder and keeps live execution literally false, consistent with the existing release gate. No real key is baked into an image, frontend artifact or repository. The secret scanner also checks a locally configured Gemini key for accidental Git-visible copies.

A locally built API image contains the implementation; ignored `.local/gemini.dev.yaml` records its local development override. Default selection remains Mistral and all live keys remain placeholders. Existing database/catalogue/itinerary data is preserved. Source builds and future approved release builds include the same adapter.

Browser screenshots now default to a new ignored run directory (`.local/browser-screenshots/<run timestamp>`), rather than overwriting historical checked-in evidence. `PHASE6_SCREENSHOT_DIR` is an explicit optional output override. No historical screenshot was restored/deleted by this task.

## References

- [Google Gemini 2.5 Flash and account access](https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash)
- [Native generateContent API and UsageMetadata](https://ai.google.dev/api/generate-content)
- [GenerateContent thinking configuration](https://ai.google.dev/gemini-api/docs/generate-content/thinking)
- [Official FunctionDeclaration / parameters_json_schema definitions](https://github.com/googleapis/googleapis/blob/master/google/ai/generativelanguage/v1beta/content.proto)

Verification results are recorded in `docs/evaluation/gemini-verification.json` after the final checks. No synthetic test is evidence of real provider account access or real model quality.

## Final verification on 29 October 2026

- **480 backend tests passed**, 111.38 seconds, current app/tests mounted into the existing test image with the already-locked cryptography dependency installed ephemerally; real disposable PostgreSQL and all provider responses mocked.
- **38 frontend tests passed**; TypeScript, production build, formatting and unchanged generated OpenAPI/type equality passed.
- **Four desktop browser journeys passed**: actual local discovery/proposal/save/review/edit/reload, static demo with APIs blocked, provider denial with stable idempotency, and the Gemini label plus Turnstile proof/fresh-proof retry flow. Live responses were synthetic, not real Gemini generation.
- Backend Ruff/format and strict mypy passed (55 application modules). Secret checks and local/production placeholder/live-off configuration checks passed. No dependency or migration was added.
- First full run: 479 passed and one existing Turnstile clock test failed because its future timestamp was created during test collection and became valid during the longer run. The fixture now computes timestamps at test execution; the runtime clock/security checks were not changed. The full rerun above passed.
- Initial browser runs encountered container startup timing, an unwritable historical screenshot path and repeatable local hybrid-search SQL timeouts. Screenshots now go to fresh ignored directories. Read-only diagnostics found stale catalogue planner statistics; `ANALYZE` refreshed only the ten named local catalogue/provenance/embedding tables. The same search then succeeded and the four browser journeys passed. No catalogue, itinerary, budget or schema rows were changed, and the 1,500 ms SQL statement timeout was not relaxed. JIT-on/off probes did not establish JIT as the cause, so no JIT setting or retrieval code was changed.

Google account eligibility, real native function-schema acceptance, generation quality, latency, token reporting and actual billing still require a later credentialed smoke test. This implementation does not claim that Gemini is better than Mistral on the application's tasks. Hosted CI and public deployment have not run.
