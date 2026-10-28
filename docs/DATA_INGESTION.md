# Automated ingestion and refresh

Phase 0 target design below. The completed Phase 2 implementation, commands, measured acceptance results and refinements are recorded in [Phase 2](PHASE_2.md). The current catalogue has 422 London places and 20 destinations; coverage is bounded and visiting conditions remain unverified. Proposed fuzzy merges, recurring schedules and production operations below are design targets, not claims of implemented features.

## Scope and source priority

No manually seeded production cities or POIs. A scope configuration may name London by Wikidata identifier, bounding box and relevant categories. It may not enumerate London attractions. Discover an initial approximately 20-city European catalogue automatically from a reproducible country/settlement/population-or-sitelink query; record selection criteria and deterministic ordering. Administrative regions, settlement types and population dates vary, so this is a bounded coverage catalogue rather than an authoritative ranking of cities.

London scope uses an explicit bounding box plus administrative membership assertions when present. Candidate inclusion is geographical and categorical, not dependent on English Wikipedia alone. Preserve a scope manifest; nearby attractions outside the supported box are excluded initially or clearly linked as `nearby` after a reviewed expansion.

**Default publish path:** Wikidata identity, coordinates, classifications, periods, styles, official websites and sitelinks; permitted English Wikipedia text for depth after the text-licensing gate. OSM enrichment is a conditional second path after the ODbL publication plan is approved. Wikidata-only ingestion remains runnable if the other sources are disabled. Thin records can be stored but are not presented as richly supported cultural recommendations.

## Pipeline stages

1. **Preflight:** validate scope, provider policy versions, rights flags, storage capacity and embedding profile. Create run manifest and reserve any paid quota. Acquire one ingestion advisory lock. No production network traffic during ordinary tests.
2. **Discover:** bounded Wikidata SPARQL queries by city scope, type groups and geographic tiles. Use keyset/entity-ID pagination and partition queries to stay below timeouts. Follow relevant class/subclass paths with an allowlist; compare counts across museum, heritage, architecture, park and neighborhood groups. Save IDs and cursors immediately. Never let the LLM construct arbitrary endpoint queries.
3. **Fetch:** batched Wikibase entity reads and permitted MediaWiki Action API page extracts using sitelinks. Persist page ID, revision ID, language, canonical URL and revision/history attribution. For Wikipedia, fetch a bounded lead/selected relevant section rather than whole articles. A missing page does not discard otherwise useful Wikidata facts.
4. **Normalize:** validate source shapes, Unicode, aliases, SI coordinates, IANA timezone and categories. Normalize multi-valued periods/themes through a versioned mapping whose assertions retain source pointers. Do not infer a theme from a name alone. Validate official websites; a source-provided URL is not yet a trusted fetch target.
5. **Resolve identity:** exact source ID first; then explicit same-as links such as Wikidata IDs attached to OSM objects; then conservative matching as below. Keep original source records and aliases.
6. **Build evidence:** normalize factual claims into source assertions, keeping conflicting values rather than overwriting silently. Record source modification separately from fetch time. Establish licence/permission metadata before any text publication or embedding.
7. **Construct semantic content:** deterministic templates first: name, location, supported categories, documented periods/styles and permitted excerpts. Describe subjective atmosphere only when supported by source descriptions; absence remains absence. Optional later LLM synthesis must cite input assertions per sentence, pass evidence checks, and count against ingestion budget. It is disabled by default and cannot add new facts.
8. **Embed:** bounded batches over changed published document hashes; locally encode with the pinned profile. Failed embeddings leave existing published vectors active and mark new documents pending. No embedding for transient prices, hours, ticket inventory or restaurant reviews.
9. **Validate and publish:** coordinates/name/source/licence gate, duplicate and content-quality checks, then atomically publish the new document version and matching vector. Quarantined records remain invisible to retrieval. Publish per-entity, not one giant city transaction; expose the last successful catalogue version until quality gates complete.
10. **Report:** discovered/fetched/changed/published/quarantined/merged counts, category coverage, attribution completeness, rate-limit events, duration, embedding CPU/RAM, costs and errors. Generate demo scenarios later from the licensed published catalogue, never synthetic production POIs.

## Deduplication and conflicts

Canonical identity is a stable internal UUID; external IDs are never rewritten on a fuzzy guess. An exact Wikidata same-as link may auto-merge only if there is no source identity/coordinate/category conflict. OSM node/way/relation may represent the same venue; do not merge a museum with its building, a collection, memorial or entrance merely because coordinates coincide.

For unmatched records generate candidates within 150 m (500 m for parks/large sites); normalized alias similarity >=0.92 plus compatible category and a matching official domain/address is a proposed conservative auto-merge gate. These thresholds are hypotheses to calibrate on a labeled sample. Otherwise leave separate or quarantine a likely duplicate for review. Review resolves identity exceptions, not manual production data entry. Ambiguous large parks/neighborhoods use source IDs/boundary evidence rather than centroid distance alone.

On merge, retain a canonical redirect and all provenance; dependent new documents regenerate, and old trip IDs resolve through redirects. On source conflict, prefer explicit source claims with clear scope and date; do not average coordinates across unrelated entities. A correction can override a broken mapping rule with an audited issue record, never fabricate missing historical content.

## Optional OSM path

Use a permitted regional PBF extract for repeatable scale, or narrowly bounded Overpass queries only where the selected instance's current policies permit. Overpass is third-party infrastructure without assumed SLA; pin endpoint/limits, identify the app, and avoid repeated full-city polling. Never use public Nominatim for systematic discovery, bulk POI extraction or autocomplete. Use existing source coordinates, so no bulk geocoding is needed.

Extract tourism/historic/amenity/leisure tags and explicit Wikidata links. Store OSM object type, ID, version, timestamp, tags, download provenance and ODbL status in a separable layer. Do not assume table separation settles derivative-database questions. OSM-based text/vectors stay out of the default Wikidata/Wikipedia index until export and licence obligations are resolved in [Sources and licensing](DATA_SOURCES_AND_LICENSING.md).

## Refresh and operational bounds

Proposed cadence: weekly rediscovery, monthly cultural-text/entity refresh, and daily processing of due failed records under a small limit. Priority exceptions include deleted entities, merged IDs and user-reported factual errors. This is periodic incremental refresh by known IDs and hashes; it is not a claim of complete streaming change capture. Conditional requests and revision IDs avoid unnecessary fetches/embeddings. Reappearance after a missing source is supported.

Source fetches: one concurrent Wikimedia request initially, approximately one request/second application ceiling, with lower limits if policies require; entity batches at most 50 IDs; 15-second request timeout, 30-second bounded discovery query, at most two retries with jitter and `Retry-After`. A larger Retry-After defers the job rather than violating it. Configure an identifying contact User-Agent and MediaWiki `maxlag`. Provider-specific caps override these local maxima.

Default run bounds: 2,000 POI candidates, 50 destinations, 30 minutes and a 500-MB temporary payload allowance; stop and report incomplete coverage rather than silently truncating discovery as complete. Limits are adjustable only through operator configuration. Large extracts are processed off the small VPS if needed; a full planet database is out of scope.

Hash normalized semantic inputs; unchanged inputs produce no new document or embedding. Source refresh can update checked timestamps without implying content freshness changed. A 404 marks a source missing, not immediate deletion; after two successful complete runs confirm missing identity and retire dependent unsupported records. Failed/incomplete city queries never trigger mass deletions. Source licence withdrawal or correction invalidates affected publication immediately and queues rebuild.

Stages commit checkpoints after each batch. Resuming the same run reuses source keys/hashes; a second run is idempotent in entity counts and embedding work. Dead-letter issues are bounded and inspectable. Backups precede large catalogue rebuilds. Maintenance jobs use a separate low-privilege role and independent cost/concurrency caps.

## Phase 2 acceptance and tests

From an empty database a single documented ingestion command discovers London and publishes at least 150 distinct culturally relevant geolocated POIs across at least five categories, each with provenance and permitted semantic text. At least 80% of a deterministic 30-record sample must contain two useful supported cultural attributes beyond name/location/category. If lawful sources cannot meet this, report the coverage failure and revise the source scope; do not fill gaps manually or fabricate attributes.

Automatically discover at least 15 destination records; progress toward 20 without hardcoding their descriptions. Test replay, interruption/resume, duplicate/conflict cases, missing coordinates, renamed pages, source deletion, 429/maxlag, changed licence, hash-only refresh and failed embeddings. A second unchanged run creates zero duplicate entities and zero unnecessary re-embeddings. Run a separately labeled small real-source smoke test to confirm endpoints; all routine tests replay permitted fixtures.
