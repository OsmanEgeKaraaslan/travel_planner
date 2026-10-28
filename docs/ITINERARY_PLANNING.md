# Deterministic itinerary planning and revision

Phase 5 now implements this design's bounded backend slice. [The implementation report](PHASE_5.md) records actual contracts, measured verification and simplifications: one shared daily window/hotel pair, fixed typed appointments, conservative date/weekly-hour normalization, explicit estimated walking, no public provider-fact injection, narrow replace/remove/lock/reorder operations and immutable owned revisions. General constraint changes produce a new proposal; arbitrary patches and conversational target inference are not implemented. APIs remain placeholders and real-catalogue plans are provisional. Phase 6 has not started.

## Responsibilities and data contracts

The LLM interprets interests, asks concise clarifications, proposes relevant candidates and explains conflicts. It never performs authoritative schedule arithmetic or invents travel time. The scheduling service consumes typed candidates, fact bundles and route results and produces a validated proposal. Provider calls happen explicitly through metered tools before planning, so retries/optimization cannot hide extra costs.

`TripConstraints` contains destination ID, timezone, date range (1–5 days), daily local start/end windows, optional start/end coordinates, interests, excluded categories/IDs, allowed transport modes, walking cap/day and maximum continuous leg, pace, optional food-break windows, currency and optional total/day budget, known fixed appointments and explicit locks. Define hard vs soft fields. Dates, known closures, fixed appointments, daily window, excluded places, mode and explicit walking/budget ceilings are hard. Relevance/diversity and “prefer less walking” are soft. Default assumptions (09:00–18:00, 8 km/day and 2 km continuous walk if unspecified) must be shown and editable; confirm accessibility requirements separately.

`ItinerarySnapshot` contains stable trip/day/item IDs; local dates and IANA zone; UTC start/end instants with offset-aware rendering; item type (`visit|break|travel`), place reference or bounded meal suggestion, duration provenance, fixed/locked flags; route legs with distance/time/geometry evidence; money subtotal, unknown price count, sources and validation state. Time/date/currency never come only from free text.

`ValidationReport={status:validated|provisional|infeasible|needs_clarification,hard_violations:[{code,item_ids,details}],unknowns:[{field,item_ids,reason}],warnings:[],totals_by_day:{walk_m,travel_s,visit_s,known_cost,unknown_cost_count},assumptions:[],input_version}`.

`TripDiff={base_revision,added_item_ids,removed_item_ids,changed_items:[{id,fields,before,after}],preserved_item_ids,reason}`. Changes are domain operations (`replace_visit`, `move_visit`, `remove_visit`, `change_constraint`), not arbitrary JSON Patch paths. Base version is mandatory for edits.

## Time and knowledge rules

Normalize provider hours into dated opening intervals plus last-entry cutoff and exceptions. Resolve local times in destination timezone, including DST changes (London uses Europe/London). Ambiguous/nonexistent DST times require deterministic explicit handling or a user clarification; never use the host machine timezone. A visit's entire duration must fit in a valid window and respect last entry. Overnight hours split across dates; date-specific closures override regular weekly hours when source authority/scope supports that.

Unknown hours do not mean open, and a provider weekly pattern cannot establish special-holiday opening. Optionally schedule an uncertain visit in a plausible daily slot only as provisional with its specific unknown visible. Outdoor access is not automatically 24/7. If user requires fully checked hours, omit unknown sites or report insufficient feasible choices. A permanent closure excludes the site; conflicting credible facts make it uncertain pending verification.

Visit durations come from verified source information if available, otherwise labeled category/pace estimates: e.g. museum 90–150 min, landmark 45–90 min, park 45–90 min. These are planning defaults, not claims about particular venues. Include a 10–15 min queue/entry buffer and a travel uncertainty buffer (proposed 15% plus 5 min per leg). Ticketed fixed-time slots come only from a user-provided appointment or an authorized available option; no simulated reservation.

## Initial algorithm

Bounded heuristic insertion is sufficient for at most 30 candidate visits across five days; no OR solver dependency initially. No claim of global optimality.

1. Validate constraints and supported city. Resolve must-see exclusions/conflicts, missing dates or ambiguous edit targets before scheduling. Never silently soften a hard requirement.
2. Retrieve and rank up to 30 candidates. Score normalized relevance, supported theme overlap and modest category diversity; apply hard exclusions and fixed appointments. Filter candidates whose known closures make all requested dates impossible.
3. Precompute haversine distances for geographic clustering and pruning. Distances are lower bounds, not verified walking routes. Select nearby groups and at most eight routing points/request under tool budgets. Request walk/drive matrix or selected legs as supported; transit is time-dependent point-to-point, never a static symmetric matrix.
4. Seed fixed appointments and locked items. For each day, evaluate remaining high-relevance candidates at every insertion position. Compute earliest feasible start from previous departure + buffered travel, then choose a fitting opening interval. Recompute downstream times including return/end leg when requested. Include lunch/break windows and entry buffers.
5. Reject insertions violating known hard constraints. Rank feasible insertions by relevance benefit minus added travel minutes and soft penalties. Proposed starting weights: relevance 1.0, travel penalty 0.01/minute, repeated-category penalty 0.1; calibrate on fixtures. Deterministic tie-break by candidate ID. Add at most six visits/day; prefer unfilled time to overpacking.
6. Perform bounded local swaps/reordering (at most 200 evaluations/day, <2 s/day and <5 s total), stopping when no improvement or time budget remains. Service should return best valid candidate found rather than spend indefinitely optimizing.
7. Fetched route coverage may be incomplete. Validate final legs against actual available responses; an estimated walk cannot become verified through optimization. If a required transit/drive leg is missing, mark that day provisional or infeasible according to strictness rather than invent time.
8. Recalculate all hard constraints from the final proposed snapshot, independently of planner placement logic. Emit status, known totals and explicit unknowns. Model explanation can use the report but cannot override it.

Routing cost is bounded: at most two route-tool calls/run, 64 matrix cells/call, no full 30-by-30 paid matrix. If coverage or candidate selection cannot fit the run budget, return a smaller/provisional plan or ask the user to narrow scope. Geographic prefiltering can reduce solution quality; show scope limits, do not claim optimal routing.

## Distance, transport and budget handling

Walking includes access/egress to transport where supplied, all visit-to-visit legs, requested hotel return and optional conservative in-site walking estimates. Track these separately so a route-derived 4 km total is not misrepresented as the entire physical effort. If internal venue walking is unknown, warn; strict walking guarantees cannot be made from street routes alone. Wheelchair accessibility requires supported accessibility facts and routing, otherwise unsupported.

If directions fail and the user permits estimates, approximate walking distance as `1.3 × haversine` with speed 4 km/h and uncertainty buffer. This heuristic can fail at rivers, motorways or closed paths: label every affected leg estimated, render a dashed straight connector, and keep the plan provisional. Never fabricate traversable geometry. No analogous default for driving/transit. Driving times from a non-traffic provider are baseline estimates and exclude unknown parking/entry delays.

Money uses destination currency with no implicit foreign-exchange conversion. Track known subtotals and explicit uncertain admission/meal/transport allowances. Estimates do not satisfy a strict verified total. Hard budget with unknown required prices yields provisional or needs clarification; an explicit user allowance can be used as an estimated cap while retaining its evidence label. Free admission requires a supported zero value; null is not free. No purchase workflow exists.

## Narrow edits and locking

Load the latest owned itinerary revision. Resolve the target by stable ID with conversational context; “the museum on day two” needs clarification if multiple museums match. Default locks preserve all other days and all unrelated visit identities. Preserve exact times as requested; otherwise permit minimal downstream shifts on the affected day only when needed and show them in the diff.

Evaluate replacement candidates for the removed interval using its neighbors, remaining daily walking/cost budget and opening windows. Recompute both adjacent legs; if the replacement is first/last include the start/end leg. Revalidate the affected day plus any explicit cross-day/global budget constraint. Other days remain byte-equivalent in normalized snapshot fields. Save a new revision only if valid/provisional within the user's accepted uncertainty policy and expected revision still matches.

If keeping everything else makes the replacement impossible, keep the old version and return conflicts plus minimal alternatives: shorter visit, different candidate or explicit permission to shift a named adjacent item. Do not regenerate the whole trip or silently remove a must-see. Two simultaneous edits produce one successful revision and one 409 conflict; never last-write-wins data loss.

## Feasibility examples and tests

Use synthetic fixtures clearly distinct from production content: A closes at 16:00, duration 90 min and last entry 14:45. Arriving 15:00 violates both duration/window and last entry even if a start-before-close check passes. B opens 13:00–17:00 with arrival 12:30: wait 30 min, then schedule if the day permits. A replacement adding 1 km each side may break a 5 km cap despite fitting time. A known price subtotal below budget with one unknown admission is provisional, never verified under budget.

Test interval arithmetic, multiple/overnight windows, DST transitions, leap/date boundaries, entry buffers, one-way/unreachable routes, non-symmetric travel, date-specific transit, missing hours, zero/null prices, meal breaks, hotel return, category exclusions, locks, duplicate prevention and targeted edit preservation. Use property tests for no overlaps and conservation of leg/item time, plus 30 end-to-end fixtures with independently checked feasibility. Evaluate relevance/travel tradeoffs by human review; do not create tests that merely assert the heuristic's own output as correctness.
