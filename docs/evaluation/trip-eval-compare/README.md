# Route quality: the app versus Gemini alone (29 Nov 2026)

25 realistic, deliberately different requests (`scenarios.json`): history, art, family, wheelchair, late arrival, night owls, early photographer, elderly couple, students on a budget, shopping, WWII, science, literature, exclusions, must-sees, five days, a layover, summer with a toddler, Gothic architecture, Paris + London, a vague request, three in Turkish, music. Each went to:

- **Gemini alone** (`baseline.json`): Gemini 2.5 Flash, temperature 0, one prompt: "Today is …. Plan this London trip as a day-by-day itinerary with times, travel between stops and food suggestions." ("London" was added after the first collection planned New York and Washington for two requests that did not name the city.)
- **The app** (`results.json`, `summary.md`): the live pipeline (understand → retrieve → select → plan with TfL/ORS legs and reported hours → narrate), estimated-travel consent ticked.

Commands: `scripts/trip_eval.py --baseline-only` and `scripts/trip_eval.py --scenarios …` inside the API container. The automatic checks are computed from the stored plans; the quality ratings below are one reviewer's reading (the coding agent), not a blind human study, which is still pending.

## What changed between the first and the final run

The first run exposed problems; each was fixed and covered by tests before the final run (601 backend tests).

| Seen in the first run | Change |
| --- | --- |
| Lunch fixed at 12:30 left 09:35-12:30 empty when a 3 h museum did not fit | Meal breaks float inside their window after the previous stop |
| A 07:00 photographer's six short stops ended at 12:20 | Up to eight visits a day; long days aim for up to seven stops |
| Days of one area held two stops and ended at 13:15 | Each day is topped up until its estimated visits and travel fill its hours (2 km, then 4 km; more spares per day centre) |
| Six museums on one day; empty evenings | At most three long indoor visits a day; evening sights scaled to the evening's length |
| "Roman history" search returned the Secretum and the Queen's House; historians got no Roman site | Specific words of an interest are also searched alone; candidates carry the interests they matched and the model is asked to cover each |
| Literature and music fans got Television Centre and Kew Bridge | New catalogue category: theatres, concert halls, opera houses (Globe, Royal Albert Hall, Royal Opera House, Wigmore Hall) |
| Covent Garden, Soho, Notting Hill, Piccadilly Circus, Oxford Street missing | "Area of London", road junction and shopping street classes added to discovery |
| "2 days from April 8" read as April 10 | A date the user wrote overrides a different model date |
| "old bookshops" triggered the shopping need | Interest words match word starts only |
| One Gemini 503 ended a plan | One retry for transient provider failures |
| British Museum planned on Christmas Day | 24-26 Dec and 1 Jan: indoor venues without dated hours are not planned |
| "I start at 7am" became 09:00; an unchecked Tower of London visit at 07:55 | An early first-day start opens the day earlier; unchecked indoor visits start from 10:00 |
| "Back at Heathrow by 17:00" planned sightseeing until 17:00 | With an airport named, the end leaves 75 min for the transfer |
| An elderly couple who "can't walk far" got seven stops a day | Limited walking or accessibility: four stops a day, days not filled to the window |

## Automatic checks (first run → final run, 25 scenarios)

| Measure | First | Final |
| --- | --- | --- |
| Plans produced | 24 | **25** |
| Failed checks (dates, diet, accessibility, walking, exclusions, must-sees, budget, out of scope) | 3 | **0** |
| Visits per day (mean) | 4.4 | 5.5 (4-5 for limited walking) |
| Idle time between stops per plan (h) | 1.68 | **0.75** |
| Largest gap at the end of a day (h, mean of plans) | 2.6 | **1.6** |
| Legs with real TfL/ORS times | 0.83 | 0.84 |
| Hard planner violations | 0 | 0 |
| Widest same-day spread (km, mean) | 2.7 | 2.9 |

## Gemini alone: verifiable errors

- **Wrong weekdays: 19 in 6 of 25 answers** (e.g. "Friday, March 10, 2027" is a Wednesday; all five days of the five-day trip are mislabelled). Opening days follow from weekdays.
- **Christmas Day:** Eurostar from Paris and the British Museum on 25 December (no Eurostar service; museum closed).
- **Closing times:** Westminster Abbey 14:00-16:30 on a Saturday; Tower of London from 09:15 on a Sunday (opens 10:00).
- **Stale facts:** "Big Ben (currently under renovation)" (finished 2022); the Museum of London at its closed London Wall site in the first collection.
- Travel times, opening hours, diet and step-free access are asserted, never checked; nothing can be saved, edited or verified.

## Quality reading (1-5; logic = fits the request, feasible = times/hours/transfers hold, flow = sensible order and geography)

| Scenario | Gemini alone L/F/Fl | App L/F/Fl | Notes |
| --- | --- | --- | --- |
| Roman & medieval historians | 5/3/4 | 3/4/3 | App now finds the Roman baths, amphitheatre and Billingsgate house, but adds Oxford Street and leaves day 3 half empty |
| Vegan art lover | 5/4/4 | 4/5/4 | Tate Modern, Barbican, Tate Britain, Saatchi; Big Ben filler |
| Halal family, dinosaurs & castles | 5/4/4 | 4/5/4 | Tower, Natural History Museum; several bridges as fillers |
| Wheelchair, royal palaces | 5/3/4 | 3/4/3 | App misses Kensington Palace; Gemini adds Queen's Gallery and Royal Mews |
| Late arrival weekend | 5/3/5 | 4/4/3 | App's evening and checked hours are right; last day thin |
| Night owls | 5/4/5 | 4/4/4 | App fills evenings until 21:44 |
| Early photographer | 5/4/5 | 4/5/4 | App starts 07:00 with outdoor stops, indoor from 10:00 |
| Elderly, low walking | 5/4/5 | 3/4/3 | Gemini: two stops, a drive, afternoon tea; app (after fix): four stops |
| Budget students | 5/4/4 | 4/4/4 | Free museums in both |
| Shopping, British/Chinese food | 5/4/5 | 4/5/4 | App now plans Covent Garden, Regent and Oxford Street |
| WWII and Churchill | 5/3/4 | 3/4/3 | Gemini adds HMS Belfast; app adds Pimlico, Whitechapel |
| Science, space and ships | 5/4/5 | 2/5/4 | Gemini: Greenwich, Cutty Sark, HMS Belfast; app: South Kensington only |
| Literature | 5/3/4 | 3/4/3 | App: British Library, both Globes; misses Dickens Museum this run |
| No churches | 4/4/4 | 4/5/4 | Exclusion held in both |
| Must-see list | 4/4/4 | 5/5/4 | All three in both; app's times are checked |
| Five days | 4/3/4 | 3/4/3 | App: two days end before 17:00 |
| Layover | 4/4/5 | 4/4/4 | App ends 15:00 after the airport fix |
| Summer, toddler | 5/3/4 | 3/4/3 | App sends a toddler to Oxford Street and Leicester Square |
| Gothic architecture | 5/4/4 | 3/4/4 | Gemini adds St Pancras and the Royal Courts of Justice |
| Paris + London | 3/2/3 | 3/5/3 | App states Paris is not planned; Gemini's Christmas-Day plan cannot work |
| Vague weekend | 4/4/4 | 4/5/4 | |
| TR: family, history, halal | 4/4/4 | 4/4/4 | Turkish understood; explanation in Turkish |
| TR: solo art, evenings | 4/4/4 | 4/4/4 | |
| TR: couple, landmarks, little walking | 4/4/5 | 3/4/3 | Gemini adds a river cruise; app (after fix): five stops |
| Music fans | 5/4/4 | 3/4/3 | Gemini: Abbey Road, Handel & Hendrix, Denmark Street; app: Royal Albert Hall, Royal Opera House, Wigmore Hall, then fillers |
| **Mean** | **4.7 / 3.6 / 4.3** | **3.5 / 4.4 / 3.5** | |

## Second source: Wikivoyage (same day, after the run above)

`results-guide.json` / `summary-guide.md`: all 25 scenarios again after adding the Wikivoyage London guide (954 listings; 379 catalogue places marked as guide-listed; 153 new places ingested from listed Wikidata IDs, e.g. Abbey Road Studios, Royal Courts of Justice reached plans) and the fixes it exposed. `results-single-day.json` rechecks four one-day scenarios after the last fix.

| Measure | Before guide | With guide |
| --- | --- | --- |
| Plans / failed checks | 25 / 0 | 25 / 0 |
| Idle time between stops (h) | 0.75 | **0.30** |
| Widest same-day spread (km) | 2.86 | **2.46** |
| Largest end-of-day gap (h) | 1.57 | 2.25 |
| Visits per day | 5.5 | 5.0 |
| Real TfL/ORS legs | 0.84 | 0.77 (TfL timeouts during the run) |

Seen in the plans: Roman historians now get London Stone, the amphitheatre, London Wall, Billingsgate Roman House and the Roman baths; music fans Abbey Road Studios, Handel Hendrix House and the London Palladium; literature the Dickens Museum, British Library and both Globes; the royal wheelchair day Kensington Palace, the Diana fountain and Hyde Park; Gothic architecture the Royal Courts of Justice.

Problems the guide run exposed, fixed before the recheck: ranking guide-listed places strictly first filled a "highlights" day with Richmond (now a bounded bonus worth 15 sitelinks); a one-day plan centred on the model's first pick (now on the densest picks); a must-see dropped when real legs pushed it past closing (now it displaces a lesser visit). Still weak: days end earlier on average (fewer fillers pass the stricter ranking); Downing Street, the BT Tower and the LSE appear as stops (guide-listed but barely visitable); "space and ships" still gets South Kensington rather than Greenwich.

## Guide-first candidate pool (`results-guide-first.json`)

Wikivoyage now decides what is worth a visit and Wikidata/Wikipedia verify and describe it: general wishes ("highlights", "famous landmarks", photos) and unmatched candidates come only from guide-listed places; places the guide does not list stay only when a specific interest found them; spares are guide listings; day fillers rank interest match, then guide listing, then fame. Wikidata checks (removed, non-site, scope), Wikipedia excerpts and Commons images are unchanged.

| Measure | Guide as bonus | Guide first |
| --- | --- | --- |
| Plans / failed checks | 25 / 0 | 25 / 0 |
| Real TfL/ORS legs | 0.77 | **0.91** |
| Largest end-of-day gap (h) | 2.25 | 2.09 |
| Idle time between stops (h) | 0.30 | 0.59 |
| Visits with reported hours | 0.25 | 0.31 |
| Visits per day | 5.0 | 4.85 |

Differences in the plans were modest: the art lover gains the Southbank Centre and Whitechapel Gallery, the elderly music lovers His Majesty's Theatre; the Roman historians' third day falls back to South Kensington museums. The run exposed one bad seed: the **London Marathon** (an event, from a guide listing) was planned as a stop. Event types (event, sporting/recurring event, marathon, festival) are now non-site types; re-checking all 1,004 active places withdrew only that one.

Still weak after both passes: Downing Street and the BT Tower appear in many plans (guide-listed, popular, barely visitable); "space and ships" still gets South Kensington; some last and arrival days are short; experiences (river cruises, shows) are not plannable.

## Things to do nearby (`results-experiences.json`)

All 25 scenarios after adding optional ideas from the guide's "do" listings (up to two per day within 1.5 km of the day's stops) and making day fillers rank interest, guide listing and whether a place can be visited before fame. The daily global spend and request caps were raised for this run with the owner's approval (`LOCAL_DAILY_BUDGET_MICRO`, `LOCAL_DAILY_REQUESTS`, development on localhost only).

| Measure | Guide first | With ideas |
| --- | --- | --- |
| Plans / failed checks | 25 / 0 | 25 / 0 |
| Scenarios with ideas / ideas | – | 25 / 98 |
| Idle time between stops (h) | 0.59 | 0.39 |
| Largest end-of-day gap (h) | 2.09 | 2.24 |
| Real TfL/ORS legs | 0.91 | 0.84 |

Good ideas seen: Boating on the Serpentine beside Hyde Park, Regent's Park Open Air Theatre on a July day, Greenwich Royal Tours and the Thames Path on a Greenwich day, a Shoreditch street-art tour, the Changing of the Guard near Westminster, Shakespeare's Globe beside Tate Modern, concerts at Wigmore Hall and St John's Smith Square for the music-loving couple.

Weak points: ideas lean to show venues (Globe 12 times, the Criterion 8, the Menier Chocolate Factory, which is a theatre, 8); the one-theatre rule misses venues named "Hall", "Square" or "Factory"; ideas ignore the season (boating and swimming in the Serpentine suggested in December); lecture venues (LSE, Gresham College) appear without event dates. The quick exterior stops did **not** go away: Downing Street 12, Charing Cross 6, BT Tower 4 across the 25 plans (the same as before); they now come from the model's selection rather than from day fillers.

## The model proposes, the catalogue verifies (`results-propose.json`, 30 Nov)

Design: [DESIGN_PROPOSE_GROUND.md](../../DESIGN_PROPOSE_GROUND.md). Gemini now names places from its own knowledge (given only verified catalogue finds for specific interests); code grounds each name in the catalogue (name search, Wikidata aliases, Wikivoyage listing name) and never plans a name it cannot ground. Same 25 scenarios; three model calls per plan as before.

| Measure | Retrieve → select (with ideas) | Propose → ground |
| --- | --- | --- |
| Plans / failed checks | 25 / 0 | 25 / 0 |
| Proposed names not grounded (never planned) | – | **5%** (0.7 per plan) |
| Real TfL/ORS legs | 0.84 | **0.91** |
| Largest end-of-day gap (h) | 2.24 | **1.85** |
| Idle time between stops (h) | 0.39 | 0.48 |
| Widest same-day spread (km) | 2.83 | 2.68 |
| Downing Street / Charing Cross / BT Tower stops | 12 / 6 / 4 | **8 / 3 / 2** |

What the ungrounded names were: places outside London (Bletchley Park, Duxford, Portsmouth Historic Dockyard), places the catalogue lacks (Sky Garden, Camden Market, Daunt Books, Cecil Court, the South Bank as an area), an event (Changing of the Guard), an excluded church (Westminster Abbey on the no-churches day) and, before an alias fix, catalogued places under another name ("Houses of Parliament", "Cabinet War Rooms"). The alias fix grounds names through Wikidata aliases; a recheck of the four affected scenarios (`results-propose-alias-recheck.json`) left only the Portsmouth museum unverified.

Seen in the plans: HMS Belfast on the WWII day, Portobello Road Market, Notting Hill and Kensington Palace in the five-day trip, Borough Market on several days, 30 St Mary Axe and the Whitechapel Gallery for the art lover, Abbey Road Studios for music fans. Regressions: the Roman historians lost the less-known Roman sites the interest search had found (London Stone, Billingsgate Roman House, the Roman baths; the amphitheatre and London Wall remain), and "space and ships" still gets South Kensington, now by the model's own choice.

### More model alternates before fillers (`results-propose-alternates.json`)

The model now gives three alternates per day (was four in total), so grounded model choices fill days before guide/fame fillers do. Six themed scenarios rerun:

| Scenario | Model picks / fillers before | after |
| --- | --- | --- |
| Roman & medieval historians | 10 / 16 | **14 / 12** (London Stone and the Roman baths return) |
| WWII | – | 11 / 4 (the Cenotaph added; Charing Cross gone) |
| Literature | – | 11 / 7 (Dr Johnson's House, Daunt Books, Cecil Court proposed but not in the catalogue) |
| Music | – | 8 / 1 (Abbey Road Studios, Royal Albert Hall, Handel Hendrix House; Madame Tussauds and London Zoo gone) |

The Roman historians' third day still holds Piccadilly Circus, Charing Cross and Downing Street, and the music day is short (three stops): with fewer fillers, a day is only as full as the model's verified names make it.

## Conclusion

Gemini alone writes more interesting, better-themed days and knows places the catalogue lacks; its days read well but contain errors a traveller would hit (wrong weekdays, closed venues, Christmas travel). The app's plans hold up (real transit times, reported hours, holiday closures, diet and access needs stated honestly, editable and saved) but are less personal and use popular fillers.

## Remaining weaknesses of the app

1. **Fillers dilute themed trips** (reduced: fillers now rank by interest match, then fame with a guide bonus). Barely visitable guide-listed places (Downing Street, BT Tower) still appear.
2. **Selection misses obvious matches** that are in the catalogue: Kensington Palace for royal palaces, Greenwich and the Cutty Sark for "space and ships".
3. **Catalogue gaps** (partly closed by Wikivoyage): Sky Garden, Denmark Street, the Royal Mews and Queen's Gallery, bookshops; Carnaby Street, South Bank and Camden were not discovered.
4. **Some days are still thin** (an East End day with one stop; Greenwich on a last day).
5. **No experiences:** river cruises, shows, afternoon tea and Christmas lights are not plannable items; Gemini's days feel complete because of them.
6. **Opening hours** are reported for about 28% of visits; the rest rely on the 10:00-17:00 assumption.
7. **The elderly/limited-walking plans** are now shorter but still list sights rather than a relaxed day.
