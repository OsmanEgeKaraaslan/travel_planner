# Turnstile for live AI requests

Implemented on 29 October 2026 under explicit user approval. All API keys remain placeholders, `ALLOW_LIVE=false`; no Cloudflare account/widget, public deployment, commit or push was created. This is an additive change after Batch 5, not authorization to start Batch 6. Database schema remains `0006_execution`.

## Flow and enforcement

Capabilities now include a `turnstile` object with `required_for_live`, a configured public site key or null, and fixed action `live_ai`. The secret is never returned. Live capability requires Turnstile configuration as well as the existing live/provider gates.

`frontend/src/TurnstileCheck.tsx` loads Cloudflare's fixed script only after the visitor selects live AI. Local search/planning and the static demo do not load it. Expiration/error clears the in-memory proof; submit waits for a proof. Every attempt refreshes the widget. Retries preserve the original body/idempotency key and obtain a fresh proof. Tokens travel only in `X-Turnstile-Token`, never in model input, conversation bodies or localStorage.

`AgentService.admit` enforces verification for every new live-mode admission, including explicit paid tools and direct API callers. Ownership, expiry/revocation, idempotency and the live switch are checked before network verification. An identical admitted request returns its existing run without a second proof/dispatch; a changed body with the same key conflicts. Verification runs outside DB transactions/global admission locks. The normal locked admission path then rechecks all existing ownership, concurrency, quota and budget invariants before reservation/run creation.

`backend/app/turnstile.py` posts only secret and proof to the fixed HTTPS Siteverify endpoint. It validates literal boolean success, exact configured hostname, action `live_ai`, and timezone-aware challenge time within 300 seconds (30 seconds forward clock tolerance). Missing/malformed/rejected/consumed/stale proofs, wrong host/action, placeholders, malformed/oversized responses, redirects and service failures fail closed. Public Cloudflare test-key prefixes are rejected in production. Normal TLS verification, socket timeouts, streaming size/elapsed bounds, no environment proxies, no redirects and no automatic HTTP retry apply. Siteverify enforces single-use redemption. No reusable verified-session bypass or token cache exists.

Verification traffic is bounded independently: two simultaneous checks, ten attempts per derived network key/minute and thirty per process/minute, with bounded retained keys. These are process-local controls; authoritative spending remains in PostgreSQL. Siteverify receives no message, itinerary or user IP from the backend. The browser widget processes technical browser signals; review Cloudflare privacy and availability before real activation. Errors expose fixed codes without raw responses/secrets/tokens.

Existing quotas are unchanged: two active runs globally and one per owner/network; anonymous live usage three/day and one/minute; maximum $0.10/run financial envelope, global $1/day and $10/month. Verification grants no ownership, mutation approval, consent or extra quota.

## Placeholder setup

Local `.env` and `.env.example` contain:

```dotenv
TURNSTILE_SITE_KEY=placeholder-not-configured
TURNSTILE_SECRET_KEY=placeholder-not-configured
ALLOW_LIVE=false
```

Development Compose forwards these settings. Production Compose mounts `SECRETS_DIR/turnstile_secret` through `TURNSTILE_SECRET_KEY_FILE`; only the public site key is nonsecret configuration. Bootstrap creates eight files: seven existing credential/key files plus the Turnstile placeholder. Never configure both inline and file-based secret values. Existing development credentials, Wikimedia contact and data are preserved.

Later activation requires a Cloudflare widget restricted to the exact hostnames, real keys, reviewed provider policies/budgets, server restart and the existing `enable-live` command (now also checking Turnstile readiness). Keep the secret out of Git and Vite/public variables. No real widget was provisioned or tested. Cloudflare's test keys must not be used for production protection.

The release CSP adds only `https://challenges.cloudflare.com` to script/frame origins. Rebuild the web image before release; historical Batch 5 image tags have not been deployed with new configuration. Live execution remains explicitly false in release Compose.

## Local development bypass

Added on 22 November 2026 at the user's request so live AI can be tried locally without a Cloudflare widget. Set `TURNSTILE_DISABLED=true` in the ignored `.env` (default `false`; development Compose forwards it, release Compose does not).

- Settings validation refuses to start when it is set with `APP_ENV=production` or with an `ALLOWED_ORIGIN` whose host is not `localhost`, `127.0.0.1` or `::1`.
- `Turnstile.verify` returns without a network call; `Turnstile.ready` (bypassed or configured) replaces `configured` in `live_enabled`, `enable-live` and the operator status, which also reports `turnstile_bypassed`.
- Capabilities report `required_for_live: false` and `site_key: null`; the frontend then neither loads the widget nor waits for a proof. The real verification path, its fail-closed behaviour and the production test-key rejection are unchanged.
- All other gates still apply: `ALLOW_LIVE`, reviewed provider policy, the `enable-live` switch, ownership, idempotency, concurrency, quotas and budgets.

Verification: 502 backend tests passed against disposable PostgreSQL (new cases: bypass rejected outside local development, accepted on loopback, no Cloudflare call when bypassed, placeholders still fail closed without it, bypassed admission still hits the concurrency limit, capabilities omit the site key). Ruff, format and strict mypy passed. Frontend: 43 Vitest tests, TypeScript and Prettier passed. No browser journey was run for this change.

## Verification

- **448 full backend tests passed** in 86.73 seconds against disposable PostgreSQL; external replies mocked. Final focused Turnstile regression: **27 passed**, including final streaming behavior.
- **38 frontend tests passed**: widget setup/expiry/error/retry/unmount/script failure, proof-only live header transport and no persistence. TypeScript/build/generated-contract equality/formatting passed.
- **Four desktop browser checks passed** directly against the updated port-8000 app: real local discovery/proposal/save/review/edit/reload; API-independent demo; provider denial with idempotent live retry; proof gating and fresh-proof retry. The Turnstile check also passed with fully synthetic bootstrap replies for CI independence. No real Cloudflare verification success is claimed.
- Initial preview-proxy browser checks failed during initialization. Direct-app checks passed; `PHASE6_BASE_URL` now selects this mode without the preview proxy. The prepared CI workflow adds the standalone synthetic Turnstile check; hosted CI has not run.
- Ruff, strict mypy (54 app modules), secret scan, Compose secret/live-off checks and network-disabled Caddy/CSP validation passed. No dependency was added.
- Dedicated actual-verifier integration tests cover rejection before run/reservation/dispatch, consumed proofs, HTTP bypass attempts, replay/conflict and unchanged concurrency controls. Existing provider/accounting tests explicitly mock this separate verification seam.

Current schema snapshot: `docs/evaluation/turnstile-openapi.json`; generation/checking uses it while preserving historical Batch 4 snapshots. No DB migration is needed. The local app runs the new locally built API image, recorded by ignored `.local/turnstile.dev.yaml`; standard source builds include the same feature. The existing journey test regenerated `docs/evaluation/batch2-review.png`. An automatic approval check rejected restoring it from HEAD to avoid risking uncommitted work; it is preserved for review.

Official references: [server verification](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/), [explicit widget](https://developers.cloudflare.com/turnstile/get-started/client-side-rendering/), [CSP](https://developers.cloudflare.com/turnstile/reference/content-security-policy/).
