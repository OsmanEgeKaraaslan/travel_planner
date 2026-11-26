# Plan: understand → retrieve → select → verify → narrate

Status (25 Nov 2026): phases 0–5, 7 and 8 implemented and measured; phase 6 done (area grouping for multi-day trips); phase 9 pending (re-run after the TfL timeout change, human rubric, README, demo). See [TRIP_PIPELINE.md](TRIP_PIPELINE.md).

## Goal

A natural-language trip request ("my mother uses a wheelchair, I am vegetarian, we love history and want photos at famous places, two days") produces a London plan that is at least as useful as a general chatbot's answer and better on logistics, with every need either applied or explicitly reported as unverifiable. Success is measured against baselines, not asserted.

## Target architecture

```
message
  → ① UNDERSTAND (LLM, strict JSON): intent, dates, days, interests, must-see names,
       accessibility, diet, walking tolerance, pace, budget, other_needs[] (free text)
  → ② RETRIEVE (code): per-interest RAG + popularity + photo + accessibility filters → ≤30 candidates
  → ③ SELECT (LLM): choose and order stops from the candidate ids only, with a reason tied to the user's words
  → ④ VERIFY & SCHEDULE (code): area clustering, timetable, TfL/ORS legs (step-free when needed),
       opening hours, food near meals with diet/wheelchair conditions; infeasible picks returned with reasons
  → ⑤ NARRATE (LLM): per-stop "why" and photo tip citing only supplied sources; unsupported sentences dropped;
       a needs-coverage list: applied / partly verified / not verifiable
```

Three fixed model calls, no loop. The existing agent loop stays for free questions and edits; ① routes by intent. All existing gateways, budgets, quotas, receipts, ownership and tests remain.

## Verified facts this plan relies on (25 Nov 2026)

| Claim | Status |
| --- | --- |
| Geoapify `conditions` include wheelchair(.yes/.limited), vegetarian, vegan, halal, kosher, gluten_free | Documented (from docs summary). Comma semantics (AND/OR) unconfirmed: test live in phase 6 |
| Geoapify returns conditions inside `categories`, not a separate wheelchair/diet object | Documented response table; no example payload |
| Geoapify categories: `tourism.attraction.viewpoint`, `tourism.sights.bridge/tower/castle/memorial`, `commercial.marketplace`, `heritage` | Documented; no square/palace keys in Geoapify (our catalogue uses Wikidata classes instead) |
| TfL Journey Planner `accessibilityPreference` (StepFreeToPlatform, StepFreeToVehicle, NoSolidStairs…) | Documented in TfL swagger |
| Wikidata P18 = image (Commons file) | Confirmed |
| Commons images need per-file attribution (creator, licence, link); hotlinking allowed but discouraged | Confirmed; licence metadata via the Commons API (`extmetadata`) to be verified in phase 2 |
| OSM wheelchair/diet tags are incomplete | Expected; missing data is shown as unknown, never as suitable |

## Phases (each ends with tests and a short doc update)

0. **Commit current work** in logical commits (owner approves; no push without approval).
1. **Evaluation first.** 12 persona scenarios (wheelchair, halal, vegetarian, low walking, history, photos, budget, dated arrival/departure, two cities asked → London-only reply, …). Automatic checks: real places only, dates, feasibility, walking caps, step-free legs when required, diet-filtered food, every stated need applied or reported. Owner-reviewed rubric for relevance and usefulness. Baselines: the same Gemini model alone (no app), and ChatGPT answers pasted manually by the owner. Measure the current system before changes.
2. **Catalogue.** Add Wikidata classes (bridge, palace, square, market, tower, garden, viewpoint/observation deck); per-category limit up to 250; popularity from Wikidata sitelink count; P18 image with Commons author/licence. Migration + re-ingestion (~30–60 min, no paid calls).
3. **Understand.** `TripRequest` schema with `other_needs`; clarification for missing dates/city; intent routing.
4. **Retrieve.** Per-interest search, popularity/photo weighting, accessibility pre-check through Geoapify for candidates when required.
5. **Select.** Model picks from candidate ids with reasons; server rejects unknown ids and over-long lists.
6. **Verify & schedule.** Area clustering (one area per day), 4–6 stops/day by pace, transit by default for low walking, TfL step-free preference, Geoapify hours, food with diet/wheelchair conditions and cuisine.
7. **Narrate.** Grounded text with source ids, validator, needs-coverage list.
8. **UI.** Narrative, photos with attribution, needs-coverage panel, food per day.
9. **Re-run evaluation**, publish results honestly (wins and losses), README rewrite, design-decisions doc, static demo (GitHub Pages, demo mode only; separate approval).

## Keys

| Key | Status |
| --- | --- |
| Gemini, Geoapify, ORS, Tavily | Configured |
| TfL (free, api-portal.tfl.gov.uk, "500 requests" product) | **Needed** before phase 6 live checks |
| Wikidata / Wikipedia / Commons | No key (contact User-Agent already set) |
| OpenAI | Not needed: ChatGPT baseline answers are pasted manually |
| Turnstile, Brave, Mistral | Not needed for local use |

## Risks

- Gemini 2.5 Flash may select or narrate poorly; Gemini 2.5 Pro for ③/⑤ is an option on the same key (a few cents per plan).
- Missing OSM tags limit accessibility and diet verification; the app must say so.
- Re-ingestion changes the catalogue: retrieval gates must be re-run and may need recalibration.
