# Trip evaluation: baseline before the pipeline redesign (25 Nov 2026)

`scripts/trip_eval.py` ran 12 persona requests through the live app (Gemini 2.5 Flash, TfL, ORS, Geoapify; estimated-travel consent ticked) and asked the same model alone for the same trips. `results.json` holds every plan, the automatic checks and the model-alone answers; `summary.md` is the check table.

## What the current app gets right

- 9 of 12 requests produced a plan; dates and day counts were right in all 9, none in the past.
- Hard exclusions held (no museums when asked) and low-walking requests switched to public transport.
- Most plans had real TfL/ORS legs (share 0.5–1.0) and food near meal breaks on most days.

## Where it fails (and what the redesign addresses)

| Problem | Evidence | Planned fix |
| --- | --- | --- |
| Needs outside the tool schema are silently dropped | vegetarian, halal and gluten-free requests got unfiltered food; wheelchair and budget never reached planning | Phase 3 `TripRequest` with diet/accessibility/budget + `other_needs`; phase 6 Geoapify conditions, TfL step-free |
| No way to name must-see places | "Westminster Abbey and the Tower of London" ended in `INVALID_MODEL_ACTION` | Phase 3/5: names resolved to catalogue ids by search, model selects ids |
| Model-loop fragility | wheelchair request hit `TIMEOUT`; arrival/departure request used two model decisions, then the regeneration hit the tool cap, so the plan kept estimated legs and got no food | Fixed three-call pipeline, no loop |
| Time windows ignored | landing 11:00 / flying 15:00 still produced full 09:00–18:00 days | Phase 3 arrival/departure fields; phase 6 day windows |
| Poor geography | arrival day paired Kingston upon Thames with Temple Bar (122 min apart) | Phase 6 area clustering, one area per day |
| Thin days | 2–3.3 visits per day on average | Phase 2 broader catalogue + popularity; phase 6 4–6 stops by pace |
| Out-of-scope cities | "Paris and London" completed with nothing and no explanation | Phase 3 intent/scope with an explicit London-only reply |
| No explanation | no plan says why a stop was chosen or which needs could not be verified | Phase 7 grounded narration + needs-coverage list |

`diet_applied`, `accessibility_applied`, `budget_applied`, `out_of_scope_reported` and `unmet_needs_reported` are recorded as failures because the current schema cannot express them, not because a check was skipped.

## Model-alone baseline

The model alone answered all 12 requests with fluent day-by-day text (1.7–4 k characters each). It is not checked automatically: its places, travel times and restaurants are unverified free text. Human review uses the rubric below; the owner may add ChatGPT answers to `chatgpt.json` as `{ "<scenario id>": "<answer>" }` for the same review.

## Human rubric (1–5 each, per scenario and system)

1. Respects every stated need (diet, access, walking, dates/times, exclusions, must-sees).
2. Stops are real, open-able and sensibly grouped by area.
3. Travel times and food suggestions are plausible and usable.
4. Matches the person's interests and explains choices.
5. Honest about what is unknown or unverified.

Rerun after each phase: `docker compose cp scripts/trip_eval.py api:/tmp/` then `docker compose exec api python /tmp/trip_eval.py --out /tmp/trip-eval --baseline`.
