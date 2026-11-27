# Trip evaluation: owner-chosen personas (26 Nov 2026)

Five new requests chosen by the owner ([scenarios.json](scenarios.json)), run through the live app with `scripts/trip_eval.py --scenarios`. `results.json` is the first run; `results-rerun.json` repeats the two family requests after the fix below. Results now also hold food tags, the narrated overview and need statuses.

| Persona | Plan (visits) | Notes |
| --- | --- | --- |
| Two 23-year-old history fans, 3 days, keen walkers | St Paul's · London Bridge · Monument · Tower of London · Tower Bridge / British Museum · British Library / Natural History Museum · Science Museum · V&A | Walking mode; all 7 legs real. Roman sites (e.g. the Mithraeum) were not picked |
| 33-year-old vegan art lover, 2 days | National Gallery · Royal Academy · Buckingham Palace · Big Ben / Lambeth Bridge · Tate Britain · Vauxhall Bridge · Westminster Abbey · Saatchi Gallery | Every food suggestion tagged vegan |
| Muslim family with two kids, 2 days | British Museum · British Library · Waterloo Bridge · Hungerford Bridge / London Eye · Big Ben · Buckingham Palace · Hyde Park | Every food suggestion tagged halal; slow pace for children |
| Solo traveller, 1 day, "the best of the city" | British Museum · British Library · Big Ben · Buckingham Palace | |
| Muslim family, son uses a wheelchair, 2 days | rerun: British Museum · British Library · Waterloo Bridge · Hungerford Bridge / London Eye · Big Ben · Buckingham Palace · Hyde Park · Natural History Museum | rerun: step-free TfL legs, 400 m walking legs, all six suggestions tagged halal and wheelchair |

All five produced plans with every leg from TfL (or ORS for walking), every stated need listed and explained.

## Found and fixed

- **"Our son uses a wheelchair" was missed.** The understanding step returned accessibility `none` and copied the whole message into `other_needs`, so step-free legs and wheelchair food filters were skipped (accessibility check failed). The server now backs up the model on safety-relevant needs (`trip_pipeline.backstop`): a wheelchair mentioned anywhere sets accessibility, children mentioned set `with_children`, and an "other need" repeating a whole message is dropped. The rerun passed the accessibility check.
- **Westminster Cathedral was withdrawn** by the new "no place to visit" ingestion rule: Wikidata types it "unfinished building" (its interior decoration). That type is no longer treated as "not standing"; the cathedral is active again.

## Catalogue: places with nothing to visit

Ingestion now also withdraws places whose Wikidata types are all non-site types (a Roman city, a collection, an organisation, a business, an electoral ward) or that were never built or are lost settlements (proposed bridge, abandoned project, former settlement). A dry run over the 765 active places matched only Londinium, Noviomagus Cantiacorum, Garden Bridge, Biota! and Jacob's Island; museums that are also charities or public bodies keep their museum type and stay. No hand-picked place list is involved.

## Follow-up: shopping, British and Chinese food, photos (27 Nov 2026)

[scenario-shopping.json](scenario-shopping.json), [results-shopping.json](results-shopping.json). A 25-year-old woman, 2 days. Plan: London Eye · Big Ben · Buckingham Palace · Trafalgar Square · British Museum / Tower Bridge · Tower of London · London Bridge · Millennium Bridge · St Paul's Cathedral. Food: British near Buckingham Palace (Browns Victoria, Bill's, The Ivy), Chinese near the Tower (River House). Before this change cuisine was not passed to the food search, and "shopping" vanished without a need entry; now it is reported as `partly` (no shops in the catalogue). The model still chose no market for this plan.
