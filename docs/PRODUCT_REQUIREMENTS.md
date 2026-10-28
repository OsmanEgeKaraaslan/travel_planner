# Product requirements

Original Phase 0 product specification, updated for current scope on 26 October 2026. Phases 1–6 are implemented in their documented local/placeholder modes; see [Phase 6](PHASE_6.md) for achieved behavior and measured limits. Public-release requirements below remain Phase 7 gates.

## Purpose and audience

Help independent cultural travelers turn interests into relevant places and a usable schedule. The differentiator is evidence-backed cultural discovery plus practical constraints and precise conversational editing. This is a public solo-developer portfolio application with deliberately bounded traffic and spending.

## MVP coverage

English-language input/output and sourced content. Automatically discover about 20 European cities/regions; London alone is `planning_supported`. Other destination cards are `discovery_only`; never route a user into an unsupported itinerary workflow. Expansion means adding a city scope and passing the same ingestion/evaluation gates, not writing a new subsystem.

Plan 1–5 consecutive days, at most 6 attraction visits/day, typically 3–4. Dates, daily start/end windows, interests, visit pace, walking limits, allowed modes and optional budget are structured constraints. Hotel coordinates or a chosen central start point are optional; show the assumed start point. Budget covers selected attractions, meals and transport in the destination currency, excluding accommodation and flights. Unknown costs prevent a claim that a hard budget is satisfied. Party defaults to one adult, with any provider quote labeled accordingly; complex family/discount pricing is deferred.

## Required journeys

| Journey | Expected behavior | Acceptance evidence |
| --- | --- | --- |
| Similar destinations | Interpret historical atmosphere, architecture and subjective preferences; rank supported source-backed matches | Relevant cards explain matching themes and show discovery/planning coverage |
| Interest-based places | Search London by medieval warfare, castles or military history using semantic and structured evidence | Map and cards agree on stable place IDs; each explanation cites evidence |
| Plan a trip | Collect missing essential constraints, retrieve candidates, check facts selectively and schedule | Timeline includes visits, travel, breaks, assumptions and constraint report |
| Check visiting info | Show source, checked time, applicable date and unknown/expired status per field | Missing hours remain unknown; snippets never become verified inventory |
| Replace one visit | Resolve the requested item, replace only that item, recompute necessary neighboring legs and validate | Unaffected days/items keep IDs and content; conflict returned if constraints cannot hold |
| Resume | Reload conversation and latest saved trip using the same session | Browser reload preserves version and ownership; other sessions are denied |
| Credits exhausted | Explain quota state and offer demo | Demo chat examples/cards/timeline work without paid network calls |

## Evidence and capability language

Use `official_checked`, `provider_reported`, `estimated`, `unknown` and `conflicting` as evidence states. Track freshness separately (`fresh`, `stale`, `expired`) and capability separately (`live`, `cached`, `demo`, `unsupported`). A recent fetch of an old hours statement does not establish date-specific opening. Prefer “official source checked at…” over “guaranteed.” `availability=available|unavailable|unknown` is a different field, and can be non-unknown only from a supported, authorized inventory response for the requested date/product/party.

An itinerary is `validated` when known hard constraints pass with adequate inputs, `provisional` when relevant facts are unknown, `infeasible` when a hard conflict exists, or `needs_clarification` when key constraints are ambiguous. None guarantees future operations or accessible entry. User-requested accessibility is not inferred from ordinary walking directions or walking tolerance.

## UX specification

Desktop: chat column, selected recommendation/timeline panel, synchronized Leaflet map. Mobile: Chat / Plan / Map tabs with persistent selected-place state. Cards show cultural relevance, location, category, evidence links and coverage. Timeline groups by destination-local date, showing arrival/departure, duration, leg mode/time, known cost subtotal and missing facts. Dashed straight lines indicate estimates; provider routes use their returned geometry and labels.

Place drawer contains sourced cultural context, official site, visiting facts with timestamps and attribution, and ticket link with explicit availability status. Sources open safe external tabs. Source and attribution controls must remain keyboard accessible; map attribution is always visible. Provide a list alternative to every map action, focus management, screen-reader announcements of state changes, adequate contrast and reduced-motion support; target WCAG 2.2 AA in Phase 6 checks.

Submission shows queued/running stage and cancel button. Partial results are labeled; a stalled run can be reloaded via persisted status. Errors distinguish invalid constraints, provider failure, exhausted quota and version conflict. A retry uses the same request key for transport retry; an intentional rerun gets a new key and consumes quota. Never silently bill repeated retries.

No signup is required. An opaque anonymous cookie owns trips on this browser. Initial public live access is anonymous but heavily restricted; operator-created invite accounts may receive larger quotas. Cross-device signup, social login and sharing are deferred. UI explains that losing the cookie loses access. Current session revocation denies access; new permanent itinerary deletion was not authorized and is not implemented. Final public retention/deletion policy remains an explicit Phase 7 decision.

## Non-functional goals

- Retrieval p95 below 1 second for the launch catalogue on the measured VPS; plan response target p95 below 60 seconds with a hard 90-second execution deadline.
- Zero known hard scheduling violations in the release fixture suite; zero invented inventory claims in the adversarial suite.
- No billable work begins without budget admission. Demo remains independent of AI/search/provider availability; map tiles may fail with list/timeline still usable.
- Every displayed historical claim has retrievable evidence. Data coverage gate measures semantic usefulness, not just record count.
- Logs contain request IDs, timings, token/credit accounting and failure classes without raw conversations or API keys.

These are acceptance targets to measure later, not achieved results.

## Explicitly deferred

Detailed collection/artwork search; licensed review-based dining embeddings; specialized photography viewpoints; learned user preferences/history-based recommendations; monitoring and proactive trip changes; full itinerary support beyond London; advanced transit optimization; booking, reservations and payments. Photography-related cultural landmarks can appear in ordinary results without claiming surveyed viewpoints. Basic restaurant suggestions and optional basic TfL leg estimates are MVP integration candidates, not semantic review search or a transit engine.

## Product evaluation

Use 40 human-labeled discovery queries (20 places, 20 destinations), 30 scheduling fixtures and 20 adversarial/failure conversations initially. Include the three example prompts, uncommon history themes, missing dates, low walking tolerance, closed venues, no route, unavailable provider and narrow edits. Record relevance, evidence correctness, feasibility, edit preservation, latency and cost; detailed gates are in [Roadmap](ROADMAP.md). Human evaluation labels are allowed and must not become manually seeded production knowledge.
