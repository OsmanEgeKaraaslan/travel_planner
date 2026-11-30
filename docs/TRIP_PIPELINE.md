# Trip pipeline: understand → retrieve → select → verify → narrate

Implemented 25 November 2026 (plan: [PLAN_TRIP_PIPELINE.md](PLAN_TRIP_PIPELINE.md); baseline: [evaluation/trip-eval-baseline](evaluation/trip-eval-baseline/README.md)).

## Why

The first measured version let Gemini drive a tool-choosing loop. Real runs showed the loop dropping needs the tool schema could not express (diet, wheelchair, budget), failing on must-see names, timing out, regenerating plans until a limit, and never explaining its choices. The model now has three bounded jobs; everything that decides what is real or feasible is code.

## Flow (live, Gemini, `task=auto`)

| Step | Who | What | Code |
| --- | --- | --- | --- |
| ① Understand | Gemini, strict `responseJsonSchema` | `TripRequest`: intent, dates, days, arrival/departure hints, daily hours (`day_start`/`day_end`), interests, must-see names, avoided categories, accessibility, walking, pace, diet, budget, children, free-text `other_needs` | `trip_pipeline.TripPipeline.understand`, `trip_contracts.TripRequest` |
| ② Retrieve | code | Must-see names resolved by search; each interest searched; one search per allowed catalogue category; popularity (Wikidata sitelinks) and attributed photos joined; ≤30 eligible candidates | `retrieve` |
| ③ Select | Gemini, strict schema | Picks numbered candidates with a reason tied to the user's words; unknown numbers are discarded, must-sees are always kept | `select` |
| ④ Verify & schedule | code | Planner constraints from the request (transit + walking caps for limited mobility, `accessibility_required`, pace, exclusions, must-sees, consent), daily window, lunch and dinner blocks and the evening rule, then real legs (TfL with step-free preference / ORS) and regeneration | `constraints`, `refinement.py`, `AgentService.refine` |
| ⑤ Narrate | Gemini, strict schema | Overview, per-stop "why" and photo tip citing numbered excerpts, a note per need | `narrate` |

Intent `question` falls back to the existing tool loop after ①; `out_of_scope` ends after ① with the reason. Each step is stored as an ordinary run receipt (`understand_trip`, `select_trip`, `narrate_trip`), so ownership, replay, SSE, budgets and the 12-step/20-request/4-model-call limits are unchanged. A plan request uses three model calls.

## What the server, not the model, decides

- **Needs coverage.** Statuses are computed by code: `applied`, `partly`, `not_applied` or `not_verifiable` (e.g. halal food is `partly`: meal breaks link to a map search, restaurants are not checked; "avoid crowds" is `not_verifiable`; Paris is `not_applied`). The model may only add a note.
- **Narration checks.** Stops not in the plan are dropped; cited excerpt numbers must belong to that stop; a photo tip without a valid citation is removed. Opening hours, prices, accessibility and crowd levels are never asserted.
- **Meal breaks, not restaurant lists (27 Nov 2026).** Restaurant suggestions were withdrawn. In Greater London OpenStreetMap holds about 22,400 restaurants, cafes and fast-food places against about 35,300 registered with the Food Standards Agency, but only ~325 carry a halal tag and ~1,160 a vegan one, and there is no quality signal; the suggestions were nearest-first and incomplete for exactly the diets that needed them. Each lunch/dinner block now names the stop it follows, and the browser offers a Google Maps search link for "<diet> <cuisine> restaurants near <stop>" (cuisines take turns per meal). The link is built in the browser from the plan; the app fetches and stores no restaurant data. The `search_restaurants` tool remains for the model-driven loop.
- **Daily hours and evenings (27 Nov 2026).** Chat plans run 09:00–19:00 unless the user states or implies hours. Only impossible hours are refused (a day starts 05:00–21:00, ends by 23:30 and lasts at least two hours); a refused value is reported in the "Daily hours" need. A late arrival is no longer dropped: when less than two hours of the usual day remain, the first day becomes an evening of about three hours (until 23:00 at the latest; `TripConstraints.first_day_end`), and an arrival or departure leaving under an hour makes that a free travel day (the plan starts a day later or ends a day earlier). Previously a 16:00 landing fell outside 09:00–18:00, was reported as not applied, and the first day was planned from 09:00. A 45-minute dinner block (18:30–20:30 window) joins days that run past about 19:15. Visits to places without usable reported hours must end by 17:00 (`TripConstraints.indoor_until`, enforced in planning and validation) unless the category is seen from outside (bridge, square, monument, neighbourhood, tower); this is a stated assumption, not venue hours. Long days aim for more stops (pace count × hours / 10, at most six), and evening days add well-known outdoor sights near each day's centre as spares, preferred when topping up.

## Opening hours (27 Nov 2026)

`ingest hours` reads OpenStreetMap `opening_hours` for every element in the London bounding box that carries a `wikidata` tag (one Overpass request) and stores the value on the matching catalogue place (`places.opening_hours`, migration `0008_opening_hours`) with its OSM element links, licence (ODbL, attributed as "© OpenStreetMap contributors") and retrieval time. Matching is by Wikidata ID only. Places that lose the tag lose stored hours; values older than 120 days are ignored; two different values for one place stay unknown. Hours are volatile and never enter embedded text.

The planner reads them as provider-reported weekly hours (`planning_facts.normalize_hours`): day ranges including wrapping ones ("Sa-Th"), lists, rules without days, up to four time ranges, `off`, later rules overriding earlier days, `24/7`, `24:00`, and closed dates such as "Dec 24-26 off" applied to the trip's dates. Public/school holiday rules are skipped and holiday opening stays unverified (`HOURS_UNKNOWN`); comments, `+`, sunrise/sunset and week rules make the whole value unknown. Visits must fit reported hours; the 17:00 evening rule applies only to places without them, so a Friday-late museum (British Museum to 20:30, V&A to 22:00 in OSM) can be an evening stop. The timeline shows "Open 10:00–17:00 (OpenStreetMap)" or "Hours unverified". Seasonal rules ("Oct-Feb 06:00-18:00") apply when every trip date falls in those months; a value that closes every day ("closed" alone, as tagged for the Royal Observatory) stays unknown. Measured 27 Nov: 117 of 220 London `tourism=museum` elements carry `opening_hours`; the first refresh stored hours for 124 active catalogue places, 94 of which the planner can read (dusk/sunset, comments and date ranges stay unknown). An evening-only first day takes the area with the most sights seen from outside (`refinement.evening_first`; live, a 16:00 landing first got an area of museums and held only dinner). OpenStreetMap can simplify seasonal opening (Buckingham Palace is tagged open daily), which is why the hours are labelled as reported, not official.

## Catalogue changes

Discovery now ranks each category by Wikidata sitelink count. Ranking inside WDQS timed out for deep classes on the public endpoint, so up to four 150-item ordinal pages per category are read with their sitelink counts and ranked locally; a failed later page keeps earlier pages, and 502/504 are retried. New categories: bridge, palace, square, market (Q132510; Q37654 is the economics concept), tower, garden, tourist attraction. Places store `popularity` and an `image` (Commons thumbnail, creator, licence, links) only when attribution is complete. Migration `0007_catalogue`. Commons images are loaded by the browser from `upload.wikimedia.org` (CSP and privacy page updated).

## Results

12/12 persona requests produce a plan with every stated need listed and explained (baseline: 9/12, none explained); diet, accessibility, must-see, budget and out-of-scope needs are now handled. Details and regressions: [evaluation/trip-eval-pipeline](evaluation/trip-eval-pipeline/README.md); route quality pass: [evaluation/trip-eval-quality](evaluation/trip-eval-quality/README.md); owner personas: [evaluation/trip-eval-personas](evaluation/trip-eval-personas/README.md).

## Fixes found while measuring

- Public transport is the default mode (Buckingham Palace → London Eye exceeded the 2 km walking leg cap); `walking: keen` keeps walking.
- Arrival/departure narrow the first and last day (`TripConstraints.first_day_start` / `last_day_end`); a day without lunch time gets no forced meal block.
- One slow TfL request no longer stops the run; only the run deadline does. TfL's request timeout is 12 s.
- Run receipts are ordered numerically (`tool:10` after `tool:9`); with more than ten receipts the results previously pointed at the wrong receipts.
- The LangGraph recursion backstop is 30 (receipts, steps and model calls stay capped in the nodes).
- Interests that name a catalogue category ("bridges", "royal", "markets", "photo spots") add that category's best-known eligible places by popularity (`INTEREST_CATEGORIES`, `TripPipeline.famous`); the text search alone returned seven minor bridges and missed Tower Bridge.
- Every plan, including single-day ones, gets one spare nearby candidate per day; the planner uses it only if time remains (a single day previously ended at 13:49 after the Tower of London).
- Places that no longer stand are quarantined at ingestion: Wikidata type "destroyed building or structure" (Q19860854), or dissolved/demolished (P576) without a heritage listing, since for listed churches P576 dates the dissolved institution (live: Palace of Whitehall and Baynard's Castle were offered as royal stops; Temple Church stays).
- Two catalogue entries for one visit (within 150 m, or one name inside the other) count once (`refinement.same_site`; live: White Tower beside the Tower of London).
- The re-plan after fetching legs keeps each day's order (`keep_order`): legs are directional pairs, and re-ordering left most unused (real-leg share 0.22 → 0.93).
- Spare stops are well-known places (sitelinks ≥ 10) within 2 km, never neighbourhoods; well-known eligible places near each day's centre join the spare pool, and interests also add the best-known places whose sources mention them.
- TfL's 12 requests per run are shared between routed days (five legs a day for one or two days).
- One-day plans drop non-must picks more than 5 km from the first pick.
- Places with nothing to visit are withdrawn at ingestion: types all non-site (Roman city, collection, organisation, business, ward) or never built/lost (proposed bridge, abandoned project, former settlement). "Unfinished building" is not one (Westminster Cathedral).
- The server backs up the model on safety needs (`backstop`): a wheelchair mentioned anywhere sets accessibility, children set `with_children` (live: "our son uses a wheelchair" was missed).
- Requested cuisines (`TripRequest.cuisines`) are understood and reported `partly` covered; since 27 Nov they shape each meal's map-search link instead of an OpenStreetMap search.
- Shopping maps to historic markets and is reported `partly`: shops and shopping streets are not catalogued (live: the interest had disappeared silently).
- Connect timeout 6 s (two runs failed on 3 s connects to Gemini).
- Gemini's read timeout is 20 s (5 of 36 calls exceeded 8 s in one evaluation run).
- Commons thumbnails come from `thumb.wikimedia.org` as well as `upload.wikimedia.org`; rejected images are stored as SQL NULL.

## Propose and ground (30 Nov 2026)

The select step is replaced: the model proposes stops by name from its own knowledge and code grounds each name in the verified catalogue (see [DESIGN_PROPOSE_GROUND.md](DESIGN_PROPOSE_GROUND.md)). `TripPipeline.propose` builds the request with `catalogue_finds` (retrieved places matching a specific interest), `TripPipeline.ground` matches names by catalogue search with close-name rules (`best_name_match`: exact, contained with descriptive extra words only, or 75% word overlap), Wikidata aliases (`alias_match`) and Wikivoyage listing names. Ungrounded names are recorded on the `select_trip` receipt (`unverified`, `proposed`) and reported as a `not_applied` need; fewer than three grounded names complete from the retrieved pool. Results: [evaluation/trip-eval-compare](evaluation/trip-eval-compare/README.md).

## Wikivoyage travel guide (29 Nov 2026)

Wikidata sitelinks measure fame, not whether visitors find a place worth the time (live fillers: Pimlico, Whitechapel), and type-based discovery misses places typed oddly. `ingest wikivoyage` reads the "see", "do" and "buy" listings of the English Wikivoyage London guide pages (CC BY-SA; one bounded read through the same rate-limited Wikimedia client) into `guide_listings` (migration `0009_travel_guide`): name, kind, Wikidata ID, coordinates inside the London scope, short description, hours and price text, page and revision. First read: 30 pages, 954 listings, 617 with a Wikidata ID; 227 matched catalogue places.

- A listing whose Wikidata ID matches a catalogue place marks it as guide-listed (`TripPipeline.guide_notes`). Selection sees `travel_guide`; among equally fitting candidates the model is asked to prefer listed ones; unmatched candidates, spares and day top-ups rank by interest match, then popularity with a guide-listing bonus worth 15 sitelinks (`refinement.filler_rank`; ranking listed places strictly first filled a "highlights" day with Richmond). One-day plans centre on the densest picks, and a must-see that real legs push out displaces a lesser visit. Listed places qualify as spares below the popularity threshold.
- Listed see/do Wikidata IDs in scope that are not catalogued join the next `ingest run` as tasks and pass the usual Wikidata/Wikipedia checks (removed, non-site and out-of-scope rules apply). Buy listings only mark places. A listing never becomes a place by itself, and guide text is not shown in the app (credits name the source).
- Guide first (29 Nov): when guide listings are loaded, general wishes and unmatched candidates come only from guide-listed places, places outside the guide stay only for a specific interest (`generic_interest`, `MIN_POOL` fallback), spares are guide listings, and day fillers rank interest, then guide, then fame. Events are non-site types (the London Marathon arrived as a guide seed).
- Category guesses for seeded IDs come from listing names ("museum", "market", "bridge", ...), otherwise tourist attraction.

## Things to do nearby (29 Nov 2026)

After a plan is made, `TripPipeline.experiences` adds up to two optional ideas per day from the guide's "do" listings within 1.5 km of that day's stops (receipt `suggest_experiences`, shown under each day as "If you have time"). They are not scheduled or validated: shows, walks, tours, river trips, ceremonies, lectures. Ranking: the user's interest words (×2), activity words, evening fit when days run late, then distance; at most one theatre a day; sports centres, gyms, golf, casinos, nightclubs and cinemas are left out; a listing on two guide pages counts once; places already planned are skipped. The idea text quotes the guide with a link and CC BY-SA attribution and is labelled unchecked.

Day fillers no longer lean on fame: they rank interest match, then guide listing, then whether the category is a place people go into (museum, park, garden, market, palace, castle, church, theatre, archaeological site, attraction), and popularity only breaks ties; the capacity top-up uses only such places (evening outdoor sights are added separately). Live, fame alone had brought the BT Tower, Downing Street and Pimlico. A catalogue search that exceeds its 1.5 s bound is skipped during retrieval instead of failing the run (a cold start failed a three-day plan).

## Quality pass against Gemini alone (29 Nov 2026)

25 scenarios were run through the app and through Gemini alone; the first run's problems were fixed and the run repeated. Changes: floating meal breaks; up to eight visits a day; days topped up until their hours are filled; at most three long indoor visits a day and evening sights scaled to the evening; specific interest words searched alone with `matches` shown to the model; theatre/concert-hall, area-of-London, road-junction and shopping-street classes in discovery; written dates override misread model dates; word-start interest matching; one retry for transient provider failures; 24-26 Dec and 1 Jan indoor closures (`TripConstraints.closed_dates`); early first-day starts and a 10:00 opening assumption for unchecked indoor venues (`indoor_from`); a 75-minute airport transfer before a stated return; four stops a day for limited walking or accessibility; interests in English and explanations in the user's language (`TripRequest.language`). Results, ratings and remaining weaknesses: [evaluation/trip-eval-compare](evaluation/trip-eval-compare/README.md).

## Area grouping

For multi-day trips the selected stops are split into one area per day (`refinement.area_groups`): day centres are the highest-priority picks at least 1.5 km apart, every stop joins its nearest centre (no equal-size balancing, which pushed central stops onto far days), stops more than 5 km from their centre are dropped unless they are must-sees, and thin days are topped up with retrieved candidates nearest to that day's centre (`fill_groups`). The planner only tries a reserved candidate on its own day (`GenerateRequest.day_groups`, `Candidate.day`), and the post-route regeneration keeps each day's scheduled stops so fetched legs still apply. Measured effect: widest same-day spread in multi-day plans 5.9 → 2.8 km mean, 12.6 → 5.0 km worst.

## Known gaps

- Without the estimated-travel consent each day holds one stop until real legs exist.
- Step-free access is preferred for TfL legs but not verified for venues or restaurants.
- Evenings after dinner can stay free when no outdoor sight is left near that day's stops; the planner holds at most six visits a day.
- Admission prices remain unknown; low-budget requests are `partly` covered.
- Under back-to-back requests TfL timeouts can open the circuit breaker, leaving estimated legs.
- Whether a building is open to visitors is not in the catalogue (Crosby Hall, Lancaster House can be picked).
