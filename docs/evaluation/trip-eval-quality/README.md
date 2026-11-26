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

## Automatic checks

12 / 12 plans, no failed check (diet 3/3, accessibility, low walking, exclusions, must-see, budget, out-of-scope, needs explained 12/12). Visits per day 4.24 (pipeline run: 3.32), food near the meal break 0.97, real TfL/ORS legs 0.22 (pipeline run: 0.47; TfL coverage varies a lot between runs, see below).

## Example plans (visits only)

- **History, vegetarian, photos, 2 days:** British Museum · Millennium Bridge · St Paul's Cathedral · Tower Bridge / Buckingham Palace · Nelson's Column · Banqueting House · Big Ben · Imperial War Museum.
- **Coeliac, slow, architecture and bridges:** Millennium Bridge · No 1 Poultry · Tower Bridge · London Bridge · Barbican Estate / Banqueting House · Big Ben · Westminster Bridge · London Eye · Hungerford Bridge (all four legs on day two from TfL).
- **Must see Westminster Abbey and the Tower:** Buckingham Palace · Westminster Abbey · Big Ben · Tower of London.

## Still weak

- Real-leg coverage is low and uneven: legs are fetched one TfL request at a time inside the run deadline.
- Some lesser catalogue entries are poor stops: "Brentford" (a town), "Eighty Strand" (offices), Montfichet's Tower (a lost Norman castle without a Wikidata destroyed-type).
- Single-day plans keep all model picks in one group and can still span ~6 km.
