# Design note: the model proposes, the catalogue verifies (30 Nov 2026)

## Decision

The trip pipeline's selection step changes from **retrieve → model selects from numbered candidates** to **model proposes places by name → each name is grounded in the verified catalogue → interest search completes the pool**. Planning, routes, hours, holiday closures and narration are unchanged. Model calls per plan stay at three (understand, propose, narrate).

## Why

A 25-scenario comparison (`evaluation/trip-eval-compare`) showed the split clearly: Gemini alone chose better places (logic 4.7 vs 3.5 out of 5: Greenwich and the Cutty Sark for "space and ships", Abbey Road for music fans) but its plans contained errors a traveller would hit (19 wrong weekdays, Christmas Day travel, closed venues); the app's plans held up (feasibility 4.4 vs 3.6) but were limited by its candidate list. The model only saw ~30 candidates with a 220-character excerpt each, so it fell back on famous names (Downing Street, BT Tower), and a good place missing from the list could not be chosen at all. Each fix to that (fillers, spares, guide bonus, day balancing) moved the problem elsewhere.

The new step uses the model for what it does well (knowing which places suit a request) and keeps code in charge of what must be true (the place exists in the permitted catalogue, is still standing, is in scope; times, hours, routes and costs).

## How

1. **Understand** (unchanged).
2. **Retrieve** (unchanged): catalogue search per interest, specific words alone, guide listings, must-see resolution. Its role becomes (a) a list of `catalogue_finds` shown to the model, limited to places matching a *specific* interest (Roman sites, Dickens), and (b) the fallback pool.
3. **Propose** (new model call, strict schema): stop names with a reason and minutes, about the plan's stop count plus a few alternates, written from the model's own knowledge.
4. **Ground** (code): each name is matched to a catalogue entry: exact or near-exact name match against retrieved candidates, then a catalogue name search (eligibility filters apply), then the Wikivoyage listing name → Wikidata ID → catalogue place. A name that cannot be matched is **not planned** and is reported (receipt `unverified`, a `not_applied` need). Avoided categories are still excluded. No place enters a plan without a catalogue record from automated permitted ingestion.
5. **Complete** (code): must-sees are pinned as before; if fewer than three names ground, the plan is completed from the retrieved pool.
6. Area grouping, day balancing, planning, legs, hours, ideas and narration as before.

## Contracts and data

- `select_trip` receipt gains `proposed` (count) and `unverified` (names); its shape is otherwise unchanged. No schema migration.
- The model sees no hidden data: the request, the date range and short catalogue finds. It receives no permissions or tools.

## Measured by

The same 25 scenarios against the stored Gemini-alone answers, plus the share of proposed names that could not be grounded (how often the model suggests something the verified catalogue does not hold).
