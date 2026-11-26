# Trip evaluation: route quality pass (26 Nov 2026)

Same 12 persona requests as [the pipeline run](../trip-eval-pipeline/README.md), run through the live app after a pass aimed at plans a visitor would actually enjoy. `results.json` and `summary.md` are from the 26 Nov run without `--baseline`; the model-alone answers stay in the pipeline folder.

## What changed and why (each seen in a live plan)

| Seen in a plan | Change |
| --- | --- |
| "Architecture and bridges" got seven minor bridges; Tower Bridge was missing | Interests that name a catalogue category add that category's best-known eligible places by popularity (`INTEREST_CATEGORIES`, `TripPipeline.famous`) |
| A single day ended at 13:49 after the Tower of London | Every plan gets one spare nearby candidate per day; the planner keeps it only if time remains |
| Palace of Whitehall (burnt 1698) and Baynard's Castle offered as royal stops | Ingestion quarantines places Wikidata types as destroyed structures, or marks dissolved (P576) without a heritage listing. Listed churches whose *institution* was dissolved (Temple Church, The Charterhouse) stay. 30 places withdrawn, 765 active |
| White Tower next to Tower of London; Buckingham Palace Garden next to the palace | Picks within 150 m of, or named inside, an earlier pick are one visit (`refinement.same_site`); fill skips them too |
| 5 of 36 Gemini calls took over 8 s and ended three runs with `TIMEOUT` | Gemini read timeout 20 s (runs keep their 90 s deadline) |
| TfL returned most legs, yet plans showed 0.22 real legs | Legs are directional pairs and the re-plan re-ordered stops once real times arrived. The re-plan now keeps each day's fetched order (`GenerateRequest.keep_order`, `Candidate.order`, `planning.keep_sequence`) |
| Spare stops were a town (Brentford), an office block (Eighty Strand), a lost castle | Spares come from within 2 km, best-known first (Wikidata sitelinks ≥ 10), never neighbourhoods |

## Automatic checks

Final run (after all changes above): 12 / 12 plans, no failed check (diet 3/3, accessibility, low walking, exclusions, must-see, budget, out-of-scope, needs explained 12/12). Visits per day 4.15 (pipeline run: 3.32), food near the meal break 0.97, **real TfL/ORS legs 0.93** (pipeline run: 0.47; the run before `keep_order`: 0.22).

## Example plans (visits only, final run)

- **History, vegetarian, photos, 2 days:** British Museum · Waterloo Bridge · St Paul's Cathedral · Tower Bridge / Nelson's Column · Buckingham Palace · Big Ben · Banqueting House · London Eye (all 7 legs from TfL).
- **Coeliac, slow, architecture and bridges:** Millennium Bridge · London Bridge · Tower Bridge · Barbican Estate / Banqueting House · Big Ben · Westminster Bridge · Waterloo Bridge · Buckingham Palace.
- **Wheelchair, royal history:** St James's Park · Clarence House · Buckingham Palace · Green Park · Chelsea Physic Garden / Kew Gardens · Syon House (step-free TfL legs preferred).
- **Must see Westminster Abbey and the Tower:** Buckingham Palace · Westminster Abbey · Big Ben · Tower of London.

## Still weak

- Legs are still fetched one TfL request at a time; a day with six visits fetches the first four legs only.
- The model itself sometimes picks lesser stops (Crosby Hall, Lancaster House: not normally open to visitors). Opening for visitors is not in the catalogue.
- Single-day plans keep all model picks in one group and can still span ~6 km.
