# Trip evaluation: pipeline vs. baseline (25 Nov 2026)

Same 12 persona requests as [the baseline](../trip-eval-baseline/README.md), run through the live app after the understand → retrieve → select → verify → narrate pipeline ([TRIP_PIPELINE.md](../../TRIP_PIPELINE.md)) and the catalogue rebuild (795 places, popularity, 727 attributed photos). This run (17:01 UTC) used a 12 s TfL timeout and a 20 s pause between requests; `results.json` also holds the model-alone answers for the same requests. Every plan uses estimated-travel consent, as in the baseline. An earlier pipeline run (16:17 UTC, 8 s TfL timeout, back-to-back) had the same check results with 0.22 real-leg coverage.

## Automatic checks

| Check | Baseline (loop) | Pipeline |
| --- | --- | --- |
| Plan produced | 9 / 12 | **12 / 12** |
| Run ended with an error code | 3 (`TIMEOUT`, `INVALID_MODEL_ACTION`, empty) | **0** |
| Diet applied (every suggestion carries the tag) | 0 / 3 | **3 / 3** (vegetarian, halal, gluten-free) |
| Accessibility applied (transit, step-free preference) | 0 / 1 | **1 / 1** |
| Must-see places included | 0 / 1 | **1 / 1** |
| Low budget reported | 0 / 1 | **1 / 1** (`partly`: prices unknown) |
| Out-of-scope city reported | 0 / 1 | **1 / 1** (Paris `not_applied`) |
| Exclusions / low walking honoured | 2 / 2 | 2 / 2 |
| Needs listed with a status and plan explained | 0 / 12 | **12 / 12** |
| Visits per day (mean) | 1.86 | **3.35** |
| Days with food near the meal break | 0.62 | **0.97** |
| Share of legs with real TfL/ORS times | **0.57** | 0.46 |
| Model calls per request | 1–4, unbounded loop behaviour | 3, fixed |

Total Gemini spend for the whole day of development and all evaluation runs: about $0.27.

## What got worse, and why

Real-leg coverage is lower than the loop's. Real legs are fetched for the first plan's order; the plan is then regenerated with those receipts, and the planner may reorder or swap stops, leaving the new pairs estimated. Back-to-back runs also tripped TfL's circuit breaker earlier (8 s timeout); raising TfL's timeout to 12 s and pacing requests lifted coverage from 0.22 to 0.46. Keeping the regenerated order on the fetched pairs is the next fix.

To run this evaluation the owner approved raising the Gemini daily credit policy to 1,000; the day's provider budget account cap was updated to match (800).

## Known weaknesses seen in the plans

- **No area clustering yet.** Example: the wheelchair plan puts Queen's House (Greenwich) and Hyde Park on the same day. Phase 6 of the plan (one area per day) is still open.
- Photo tips appear only when an excerpt supports them, so many stops have none.
- Arrival/departure plans hold fewer stops (2.67/day), as expected for short first/last days.
- The human rubric (model-alone answers are in `results.json`) and the optional ChatGPT comparison are still pending.

## Example (wheelchair request, abridged)

Overview: "This plan focuses on London's royal history and beautiful gardens…". Buckingham Palace: why "official London residence … aligning with your interest in royal history", photo tip "its Neoclassical and Georgian architecture". Need *Accessibility*: `partly` — public transport and wheelchair-tagged restaurants were used; step-free access at venues and stations is not verified. Food near meal breaks: Novikov, Murano, May Fair Kitchen; PizzaExpress, Bill's, Hullabaloo.
