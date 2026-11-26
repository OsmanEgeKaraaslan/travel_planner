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
| Six-visit days fetched only four legs | TfL's 12 requests per run are shared between routed days: five legs a day for one or two days |
| A family "castles and parks" day held only the Tower of London: the castle category has minor castles, the Tower is catalogued as a museum | Interests also bring in the best-known eligible places whose sources mention them (`TripPipeline.famous(mention=...)`), and well-known places near each day's centre join the spare pool (`TripPipeline.spares`) |
| One-day plans crossed ~6 km | A one-day plan drops non-must picks more than 5 km from its first pick, and dropped picks are not offered to the planner |
| Two runs failed on 3 s connects to Gemini | Connect timeout 6 s (nothing is sent until a connection exists) |

## Automatic checks

Final run (after all changes above): 12 / 12 plans, no failed check (diet 3/3, accessibility, low walking, exclusions, must-see, budget, out-of-scope, needs explained 12/12). Visits per day 4.35 (pipeline run: 3.32), food near the meal break 0.93, **real TfL/ORS legs 1.0** (pipeline run: 0.47; before `keep_order`: 0.22), widest same-day spread 1.2–5.3 km.

TfL's journey planner itself was slow for part of the day (single requests over 20 s, circuit breaker open); one run in that window fell to 0.08 real legs. The final run waited until three probe requests answered within 5 s.

## Example plans (visits only, final run)

- **History, vegetarian, photos, 2 days:** Tower of London · Tower Bridge · London Bridge · Londinium · St Paul's Cathedral / Buckingham Palace · Big Ben · Westminster Bridge · Trafalgar Square · British Museum (all 8 legs from TfL).
- **Family with kids, castles and parks:** Tower Bridge · Tower of London · London Bridge · St Paul's Cathedral · St James's Park.
- **Wheelchair, royal history:** St James's Park · Buckingham Palace · Clarence House · Green Park · Hyde Park / Kensington Palace · Kensington Gardens · Albert Memorial · Victoria and Albert Museum (step-free TfL legs preferred).
- **Must see Westminster Abbey and the Tower:** Buckingham Palace · Westminster Abbey · Big Ben · Tower of London.

## Still weak

- Legs are fetched one TfL request at a time, so a slow TfL hour leaves estimates (labelled as such).
- The model itself sometimes picks lesser stops (Crosby Hall, Lancaster House: not normally open to visitors). Opening for visitors is not in the catalogue.
- "Londinium" (the Roman city, no single site) and buildings not open to visitors can still be picked; the catalogue has no visitor-access field.
- A low-walking request got a Hampton Court day: reasonable by transit, but far from central London.
