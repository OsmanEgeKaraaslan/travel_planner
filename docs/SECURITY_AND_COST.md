# Security, privacy and cost controls

This is the target policy across phases. The current Phase 4 implementation and its deliberate fail-closed refinements are recorded in [Phase 4](PHASE_4.md). Live provider access is disabled with placeholders, so credentialed billing/retention smoke gates remain unresolved. Durable admission, reservations, exposure settlement, cancellation/recovery and cleanup are implemented; production roles, proxy deployment, release hardening and operational alert delivery remain release work. Do not infer that a live provider or public deployment has been verified from this target specification.

## Public access model

No public account/password system initially. A 256-bit random opaque session token in a `Secure`, `HttpOnly`, `SameSite=Lax` cookie maps to a hashed session record and principal. Sessions expire after 30 days and are revocable; state-changing API requests require exact allowed Origin and a CSRF token. Never expose tokens in URLs/localStorage. Owned queries always filter by principal; unknown and unowned UUIDs return the same 404. Operator-created invite principals may have larger quotas; their issuance is offline administration, not an agent capability.

Anonymous quota is per principal plus hashed network prefix and global caps; cookies alone are trivial to reset. Keep IP/network identifiers as rotating keyed hashes (7-day key window) for abuse limits, with documented deletion. Shared NAT users can be affected; show a clear retry window. IP addresses do not establish identity. Use only Caddy-supplied forwarding headers from trusted proxy connections, never arbitrary client `X-Forwarded-For`.

## Initial limits (operator configuration)

These are conservative proposed defaults, not entitlements. All paid retries and optional providers count toward limits. “Task” means one submitted user turn/run, not the whole conversation.

| Control | Anonymous | Invite / global |
| --- | --- | --- |
| Live turns | 3/day, 1/minute burst | 20/day/principal; global request and cost caps still apply |
| Read-only API | 30/minute/session, 60/minute/network | Configurable; same global protection |
| Simultaneous runs | 1/principal, 1/network | 2 globally; busy admission fails within 5 s |
| Agent transitions | 12/run | Same |
| LLM invocations | 4/run including corrections/retries | Same; do not add hidden summarization calls |
| Input/output tokens | <=8,000 input/call; <=1,500 output/call | <=24,000 input + 6,000 output billed tokens/run; reduce remaining call allowance dynamically |
| Tools | <=12 invocations, <=20 external HTTP attempts/run | Same; individual tool caps also enforced |
| Retries | At most 1 retry per idempotent external read, 1 LLM retry within call cap | No retry on 4xx except bounded 429, policy denial, unsupported or uncertain non-idempotent results |
| Execution | 90 s/run, cooperative cancellation propagated | Same; per-tool timeouts may be shorter |
| Variable API money | <=USD 0.10/run reserved worst case | <=USD 1/day, <=USD 10/month globally; separate <=USD 1/month ingestion subcap within global total |
| Provider credits | Account-specific daily/minute quotas | Local ceiling <=80% of confirmed allowance; zero until verified/configured |

Token ceilings include provider-billed reasoning/hidden tokens where applicable; a model whose maximum billing cannot be bounded must not be enabled. Tool payloads and context are trimmed before calls, not after the provider has billed them. No automatic escalation to a more expensive model. Paid fallback requires its own configured capability/cost bounds and the same admission reservation.

## Atomic budget admission and accounting

Money is integer USD micro-units (1 USD = 1,000,000), provider credits are separate integer units. Pricing is an immutable versioned config covering maximum input/output/other token charges, search, places, routes and retry units. Unknown pricing, missing caps or an expired price review fails closed for paid work. Optional non-USD providers require an operator-approved conservative conversion cap or remain disabled.

1. Calculate a conservative run envelope before starting: maximum billable token amounts across the permitted calls + maximum external units including retries, tax/rounding allowance where billed, and a safety margin. The envelope must fit the per-run cap; otherwise reduce permitted work or deny admission, never reserve less while retaining the larger limits.
2. Begin a short transaction. Create/find applicable global month/day, principal/day, provider/day and ingestion accounts. Lock all accounts in stable ID order with `SELECT ... FOR UPDATE` (or equivalent atomic conditional updates). Check `spent + reserved + requested <= cap` for **every** applicable account and confirm runtime kill switch/concurrency admission.
3. If any check fails, rollback all allocations. Otherwise insert the uniquely keyed reservation/allocations, increase each reserved counter, create run/lease and commit. Retrying the admission request returns the same reservation/run via request-key uniqueness. Do not create partial reservations across scopes.
4. Before each provider call, transactionally check remaining run allowance and kill switch; create unique logical call record and earmark its maximum units within the reservation. Never hold locks during a network request. A zero-price provider still consumes request/credit allowance.
5. On known completion, record usage and append an idempotent `consume` event. Transfer that amount from reserved to spent across each applicable allocation in the same transaction; retain enough reserved for remaining authorized calls. Response-with-no-usage uses conservative maximum until reconciled. Unique ledger keys prevent checkpoint replay from double-settling.
6. At terminal completion/cancellation, stop/await or time out in-flight requests, conservatively charge unresolved calls, then release only unspent/unallocated remainder. A cancelled browser connection does not prove a provider stopped billing. Late usage settles against the original reservation and price version, with auditable adjustments; never credit uncertain calls merely because a timeout elapsed.
7. Crash reconciler marks expired run leases interrupted. For calls marked dispatched with unknown outcomes, retain/charge their maximum exposure; release only demonstrably undispatched remainder. Use provider request IDs/billing reports for later reconciliation when possible. Never automatically replay an uncertain call unless provider idempotency is supported and verified.

Calls are charged to the reservation's admission period, even when finishing just after midnight. New runs reserve against their new periods. Keep old accounts until all reservations settle. The ledger measures application charges/exposure; provider invoice timestamps may differ. Provider hard billing caps and prepaid credits, where available, are an additional backstop, not a replacement for this ledger.

Ingestion jobs, hosted embeddings, administrative smoke tests and demo generation use the same admission service under a separate principal/subcap. Local embeddings consume CPU and concurrency, so batch them outside busy periods. Reconciliation, cleanup and health checks never trigger model calls.

## Alerts and kill switch

Record durable alert events at 50%, 80% and 100% of daily/monthly cap and on accounting anomalies or unusual denial spikes. MVP surfaces them in protected operator logs/status; an operator-configured notification webhook/email may be added in deployment after its own credentials are configured. Do not assume an alert was delivered without delivery evidence.

Global live-enabled flag defaults false and is readable before every billable operation. Operator kill switch prevents new calls immediately after check, cancels active runs where possible and reconciles in-flight exposure. One already-dispatched call can still complete/bill; the pre-reserved envelope covers it. Provider-specific breakers open after repeated timeouts/errors and stop retry storms. Public capabilities and UI update when live tools are disabled.

## Threat model and mitigations

| Threat | Required control and test |
| --- | --- |
| Retrieved prompt injection | Treat pages/tool text as data; separate instructions/evidence; typed allowlisted tool dispatch; trusted policy outside model. Test malicious source text requesting secrets, SQL or policy changes |
| SSRF and unsafe fetches | Provider base URLs fixed in operator config. Official page fetch only approved HTTPS hosts/ports; canonicalize IDNs, reject userinfo/IP literals, resolve all addresses, block private/loopback/link-local/reserved IPv4/IPv6, validate again for every redirect, pin validated destination in connection to prevent DNS rebinding, maximum 2 redirects. Block metadata endpoints; test alternate encodings and rebinding |
| Unbounded browsing/download | No browser/tool shell. GET only; allowlisted MIME text/JSON, 1-MB decompressed body limit, bounded streaming, no cookies/auth forwarding, no arbitrary ports or proxy env inheritance. Do not follow page instructions/links automatically |
| Cross-user data access | Owner scope on conversation, run, stream, proposal, itinerary and graph thread; authorization tests for every resource/mutation |
| SQL injection / unauthorized DB operations | Parameterized SQLAlchemy expressions, fixed query builders, validated enums, no agent raw SQL; runtime DB role cannot DDL or read secrets/other schemas unnecessarily |
| XSS / link attacks | React escaped text, sanitized Markdown, no raw HTML; safe URL schemes; new tabs `noopener noreferrer` where compatible with map origin requirements; never render model JS |
| CSRF/CORS/session abuse | Exact same-origin CORS, CSRF token and Origin checks, secure cookies, expiry/rotation; direct API rate limits plus network caps |
| Cost/rate/concurrency abuse | Atomic shared ledger, per-principal/network limits, request size limits, bounded SSE connections and cancellation; test parallel admission and process restarts |
| Secret leakage | Server env/secret mounts, redaction, no browser AI keys or `VITE_` secrets, no raw provider errors, repo secret scanning |
| Dependency/data compromise | Pinned dependencies/model files, safe checkpoint deserializer, non-root images, security updates, provenance and rights gates; imported content cannot change code/config |
| Misleading travel output | Independent validator, evidence states, no claims from mocks; strict unknown handling and adversarial claim tests |

Initial HTTP body maximum 32 KB; chat message 4,000 characters; bounded pagination and result sizes. Set CSP with required tile domains, HSTS after HTTPS verification, MIME protections, and framing restriction. Escape logs and control characters. Proxy-level coarse throttling is optional; application-level PostgreSQL limits are mandatory and authoritative.

## Retention and privacy

Do not send names, emails, exact hotel/home addresses or whole conversations to search/route providers when coordinates or short interest queries suffice. Inform users which services receive their request data and that provider retention varies; do not promise zero retention without contract evidence.

Initial retention: anonymous user content 30 days since activity; invite content 90 days; run events/checkpoints/tool payloads 7 days; redacted operational logs 14 days; accounting amounts/events 90 days with content removed; provider caches no longer than permitted TTL (default none if unknown). Prune programmatically; expired facts remain historical only when licence and retention permit. “Delete session” immediately revokes access and schedules deletion within 24 hours. Encrypted backups expire within 30 days; document that deletions age out of backups rather than claiming immediate removal from immutable copies.

## Demo and verification

Generate at least three versioned scenarios from the licensed ingested catalogue: destination discovery, London interests and a multi-day trip with a recorded narrow-edit example. Export public-safe snapshots and source manifests, remove session identifiers, retain generation dates and old visiting facts as historical examples. Static scenario interactions do not call an LLM or live provider. The UI prominently labels demo mode and does not present past availability as current. No paid network dependency in the demo path; map tile failure still leaves content usable.

Tests must prove budget invariants under concurrent processes, duplicate requests, provider timeout, missing usage, cancellation, crash, period rollover, expired price config and reconciliation replay. Require no overspend beyond the reserved worst-case envelope, and zero external calls after admission denial. Network-off/invalid-key demo tests prove fallback. Security and quota controls are introduced before first public billable access (Phase 4), then hardened in Phase 7; they cannot wait until launch.
