# Data sources, provider research and licensing

Phase 4 update, 25 October 2026: adapters are implemented with user-requested placeholders, not credentialed access. No live provider account, billing/retention gate or real provider smoke test has been verified. See [Phase 4](PHASE_4.md). Mistral remains usage-billed; Brave/Geoapify advertise limited free allowances alongside paid usage, and HeiGIT supplies a free Standard routing key. Routing uses the current `api.heigit.org/openrouteservice/v2` host following the [official migration announcement](https://ask.openrouteservice.org/t/deprecating-api-openrouteservice-org-in-favour-of-api-heigit-org/7912). All actual live prices/quotas are disabled until reviewed operator configuration is supplied.

Official documentation reviewed 24 October 2026. Phase 2 completed bounded public Wikidata/Wikipedia ingestion, checked Wikipedia's reported text licence and used a pinned local embedding model. The catalogue contains 422 London places and 20 destinations; see [Phase 2](PHASE_2.md) for acceptance evidence and remaining coverage limits. An identifying operator contact is configured locally and excluded from Git and catalogue metadata. No credentialed provider accounts/contracts have been verified. Published capabilities are provisional; account-specific access, retention and rate terms must be checked again before integration. Rates below are dated observations, not permanent configuration. Legal interpretation questions are explicit launch gates.

## Persistent cultural knowledge

| Source | Proposed use | Rights and operational requirements | Decision |
| --- | --- | --- | --- |
| Wikidata | Discover cities/POIs, identity, coordinates and supported structured facts | Structured data is CC0; retain IDs/revisions and voluntarily credit. Use narrow queries, proper User-Agent, backoff; no assumed SLA | Default foundation |
| English Wikipedia via MediaWiki | Cultural context from bounded excerpts linked through Wikidata sitelinks | Verify actual page licence; normally CC BY-SA text with attribution/history and adaptation obligations. Record revision, title, author/history reference, licence and modifications | Enable only after attribution/export policy test |
| Wikimedia Commons | Optional future images | Per-file licence/author metadata; licences vary and may carry additional conditions | Images deferred; no blanket Commons licence |
| OSM regional extract / permitted Overpass | Optional geometry, categories, links, amenities | ODbL 1.0 attribution and applicable derivative database obligations; service policy separate from dataset licence | Conditional enrichment; disabled by default |
| Official attraction sites | Current visiting facts, official booking URLs | Public accessibility is not a reuse licence. Robots/access policies and site terms must permit bounded retrieval; no wholesale description copying | Approved domains/adapters only |
| Other open datasets | Later coverage gaps | Dataset-specific licence/version/attribution must be checked before ingestion | No unverified dataset enabled |

[Wikidata data access](https://www.wikidata.org/wiki/Help:Data_access) confirms CC0 structured data and recommends bounded access. The [query-service manual](https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual) documents throttling; design below its limits rather than treating them as capacity guarantees. [Wikimedia access policy](https://www.mediawiki.org/wiki/Wikimedia_APIs/Access_policy) and [API etiquette](https://www.mediawiki.org/wiki/API:Etiquette) govern identification and respectful requests.

### Publication and rights gates

For Wikipedia-derived text, expose title, permanent revision URL, history/author reference, licence link and whether shortened/modified on the place detail source panel. Carry attribution into semantic excerpts returned by API and demo artifacts. Keep licensed content notices separate from any future software licence. Do not claim Wikipedia text becomes unencumbered because it was summarized or embedded. [MediaWiki reuse guidance](https://www.mediawiki.org/wiki/API:REST_API/Policies) states that applicable project licences govern reuse.

Whether transformed descriptions or distributed embedding artifacts are adaptations and which obligations attach needs a documented assessment before redistribution. Default to treating derivative text conservatively under its source licence; do not distribute vector dumps initially. If the required policy cannot be satisfied, publish Wikidata-only templated descriptions and measure the loss of retrieval quality.

For OSM, the [OSMF licence FAQ](https://osmfoundation.org/wiki/Licence/Licence_and_Legal_FAQ) distinguishes collective and derivative databases. Keeping a source table separate does not establish legal independence. Before enabling OSM enrichment, document whether the combined canonical database is derivative, provide an appropriate ODbL data/export or reconstruction offer if required, and verify compatibility with other content. If uncertain, keep OSM-derived content out of the permanent canonical dataset; map rendering is a separate, attributed use. No assumption that a proprietary provider's OSM ancestry grants unrestricted rights to its service output.

Every source record has licence URL/version, attribution, retrieval time, source revision, permitted uses (`display`, `cache`, `embed`, `redistribute`) and rights-review status. Unknown means disabled for that use. No restricted Google Maps/Yelp scraping, review ingestion or proprietary content seeding. Wikimedia Commons images require file-level checks and are outside MVP.

## Live and supplementary providers

| Capability | Proposed default and official evidence | Cost/access observation | Fallback and unresolved gate |
| --- | --- | --- | --- |
| Tool-calling LLM | [Mistral Small 4 model documentation](https://docs.mistral.ai/models/mistral-small-4-0-26-03) | Tool calling and structured outputs documented; listed USD 0.15/M input and 0.60/M output tokens | Pin evaluated model ID and price sheet, verify reasoning-token billing and account limits. Another tool-capable provider via the same adapter, never automatic higher-cost fallback |
| Embeddings | [BAAI BGE small English v1.5 model card](https://huggingface.co/BAAI/bge-small-en-v1.5) | Local 384-dimensional model, MIT label, CPU inference; no hosted usage fee | Pin model revision/artefact checksum and runtime licence. Hosted provider is optional and requires reindex/profile gate |
| Web search | [Brave Search API](https://brave.com/search/api/) | Published Search rate USD 5/1,000 requests and USD 5 monthly credit; account/payment requirements may apply | Search snippets are leads, not verified visiting facts. Storage rights are plan-dependent; default no persistent result body or embedding. Alternative search provider must pass rights/cost gate |
| Supplementary POIs/restaurants | [Geoapify Places documentation](https://apidocs.geoapify.com/docs/places/) | Free plan advertises 3,000 credits/day; credits vary with returned result count | Use bounded nearby category search, no review semantics. OSM/Wikidata-only suggestions can be stale and clearly labeled; provider records are not automatically permanent knowledge |
| Hours/details | [Geoapify Place Details](https://www.geoapify.com/place-details-api/) | Hours may exist; details-only documented as one credit | Community-sourced data is `provider_reported`, not official verification. Approved official pages may corroborate. Verify storage, attribution and ID matching |
| Walking/driving | [HeiGIT/openrouteservice API](https://api.heigit.org/) | Free Standard key with endpoint-specific quotas; current service path is `/openrouteservice/v2` | Legacy plan URLs returned 404; verify current dashboard quotas, commercial terms and matrix limits before enabling. The deprecated API host must not be used. Geoapify routing is a possible second adapter after its own gate |
| London transit | [TfL open data](https://tfl.gov.uk/info-for/open-data-users/our-open-data?intcmp=3671) and [journey API reference](https://push-api-nile.tfl.gov.uk/swagger/ui/index.html) | Registration recommended/required for relevant live feeds; departure-date/time journey responses documented | Optional basic point-to-point estimates only after smoke test. If unavailable, show external journey-planning link and unknown duration; never simulate a transit matrix |
| Attraction tickets | Official attraction ticket URLs by default | No general public inventory API assumed; price/time statements require evidence and applicable date | Always show `availability=unknown` without authorized product/date/party inventory adapter; no purchases |
| Ticket marketplace alternatives | [GetYourGuide partner requirements](https://partner.getyourguide.support/hc/en-us/articles/13981133907613-API-integration-and-requirements) and [Booking.com prerequisites](https://developers.booking.com/demand/docs/getting-started/prerequisites) | Partner eligibility/contracts gate access, including availability | Not MVP dependencies. No inference that a public API reference grants access |

The local embedding facts and pgvector behavior should be validated during implementation against the pinned model and [pgvector documentation](https://github.com/pgvector/pgvector). Provider marketing and privacy statements can differ in scope: Brave's [API privacy notice](https://api-dashboard.search.brave.com/documentation/resources/privacy-notice) describes query retention. Do not promise zero retention to travelers; review the actual selected service terms and send minimal nonpersonal queries.

Geoapify's [pricing page](https://www.geoapify.com/pricing/) describes commercial free-tier use with attribution. It does not remove the need to inspect retention and output-licence terms. Required provider/source attribution travels with returned features; verify it on both cards and the map. Since pricing examples can differ across marketing/docs, reserve against the more conservative documented credit calculation until confirmed in the dashboard.

For TfL use the current [Transport Data Service terms](https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service), including its specified TfL/OS/Geomni acknowledgments and branding rules. Store exact required credit strings in configuration after review. Do not reproduce TfL branding or imply endorsement.

## Map and geocoding policy

Leaflet with configurable OSM raster tile URL is the small-traffic default. The [tile usage policy](https://operations.osmfoundation.org/policies/tiles/) requires visible attribution, appropriate caching/identification and no bulk/offline prefetch. Public tiles have no SLA; switch provider if traffic or terms require. The app's referrer policy must preserve the origin for tiles while avoiding itinerary/query leakage. Demo timeline/list must work if tiles fail.

Public Nominatim is **not selected**. Its [policy](https://operations.osmfoundation.org/policies/nominatim/) forbids autocomplete and systematic POI discovery and sets strict application-wide usage restrictions. Avoid it entirely for ingestion; use source coordinates. A later address-search need should use an explicitly licensed hosted service, gated by its own quota and retention policy.

## Accounts and secrets

Required for live deployment: VPS account, domain/DNS control, approved LLM API account/key. Selected optional capabilities require Brave, Geoapify, openrouteservice and TfL accounts/keys. Public Wikidata/MediaWiki reads normally need identification rather than a paid key; local model download may need network access but this public model should not require a paid account. Caddy's certificate automation does not require purchasing a TLS certificate. Backup storage requires an account unless an existing private destination is used. No ticket marketplace account is required for the official-link-only MVP.

## Integration verification register

| Gate | Due | Exit evidence | Safe result if blocked |
| --- | --- | --- | --- |
| Wikimedia text rights and excerpt endpoint | Before Phase 2 text publication | Real revision response, working attribution render, recorded licence, permitted fixture | Wikidata-only documents, explicit quality reassessment |
| OSM derivative publication decision | Before any OSM permanent import | Reviewed export/reconstruction policy and source separation manifest | OSM enrichment stays disabled |
| London cultural depth/coverage | Phase 2 | Automated counts and deterministic 30-record quality sample | Report failed scope gate; no manual POI seeding |
| LLM tool-call schema, billing and privacy | Phase 4 | Account-based bounded smoke test, cost/token reconciliation, selected model pin | Demo/retrieval only |
| Search storage and provider facts retention | Phase 4 | Current plan terms; permission matrix for URLs, observations, snippets and trip snapshots | No disallowed persistence; capability disabled if useful compliant result impossible |
| Geoapify hours/restaurant match | Phase 4 | Match accuracy sample and missing-field behavior | Unknown hours or sparse dining results |
| Directions profiles/matrix/free plan | Before Phase 5 live routes | Dashboard quota record and London route tests | Explicit estimated walking only; unknown driving/transit |
| TfL key and date range | Phase 4/5 optional | Current registration/auth test, requested-date response and attribution | External planning link; transit timing unsupported |
| Ticket inventory permissions | Future adapter only | Written/contractual access plus date/product/party response fixture | Availability unverified; official link |

Keep dated evidence in this document as gates are resolved. Recheck provider policies at release and monthly thereafter. API rights do not override underlying content rights.
