# Retrieval and semantic knowledge

Audit Batch 3 implements the enforceable retrieval gates and contextual `evidence-v3` publications described in [Batch 3](BATCH_3.md). The active benchmark has 56 frozen assistant-reviewed cases, separate positive/negative metrics, and required original-query regression guards. Chunks repeat the sourced parent identity under a 160-token total budget and link only their rendered assertions. The current publication count is 729; independent human review and sentence-level entailment remain pending. Stop before Batch 4 (telemetry/caching). The Phase 3 measurements and future design notes below are historical/target specifications where superseded.

Phase 3 implementation and measured behavior are recorded in [Phase 3](PHASE_3.md). The design below remains the target specification where it describes future tuning, optional cache/diversity or generated-answer validation. The current exact hybrid APIs passed the fixed 40-query assistant-reviewed benchmark; the user authorized later label review. No independent human evaluation or generated-answer entailment score is claimed.

## Two logical datasets

Destination documents describe supported cultural identity, historical character, architecture, atmosphere, landscapes and major attractions. Place documents describe individual cultural sites and their supported periods/styles/themes. Both use `semantic_documents` with separate owner types and enforced filters; destinations and places never compete in one untyped result list. A destination can be recommended without having itinerary support, which is a separate coverage flag.

Structured coordinates, identifiers, category, country, destination, status and tags stay relational. Embeddings encode descriptive meaning; they do not decide whether a site is geographically inside London, actually open tomorrow or within the user's remaining budget. Live hours/prices/inventory and review content never enter semantic documents.

## Document construction

One 100–300-token destination/place overview initially, plus up to three focused 200–350-token cultural sections when sufficient licensed evidence exists. Keep complete sentences, meaningful section titles and short parent identity/location prefix; overlap at most 40 tokens for split sections. Use the actual model tokenizer and reserve prefix space under its input limit. Reject rather than silently truncate a key evidence sentence. No automatic arbitrary 1,000-token article chunks.

Name/aliases/tags weight lexical matching; repeated names must not overwhelm dense content. Every chunk records owner, source assertion IDs, page revision, licence manifest, text hash, template/synthesis version and language. Unsupported traits are omitted. A sentence combining multiple facts links all required assertions. Low-content records remain searchable by name but do not receive embellished semantic profiles.

## Embedding profile

Default: `BAAI/bge-small-en-v1.5`, 384 dimensions, normalized vectors and cosine distance, CPU ONNX-compatible execution in process. Profile pins the model artefact revision, tokenizer, pooling, normalization and any quantization. Document encoding and query encoding must use the same profile and prescribed query instruction (record it in the profile). No remote arbitrary model loading or trust-remote-code at runtime.

The [model card](https://huggingface.co/BAAI/bge-small-en-v1.5) is the source for the selected model family; measured local resource usage and relevance are in the Phase 3 report. A hosted embedding adapter may return a different dimension/model and requires a new physical vector representation and complete reindex, never mixed-model comparisons. Pin/hash model files in build or controlled cache to avoid surprise runtime downloads.

Index only changed semantic hashes. Switching profile uses shadow embeddings, coverage validation, comparative evaluation and atomic active-profile change. Batch 4 caches query vectors in a bounded process-local LRU with a default 600-second absolute TTL. HMAC keys include the normalized query, loaded model/profile/revision and query instruction; sensitive-looking inputs bypass caching. Search results/permissions are never cached. See [Batch 4](BATCH_4.md) for invalidation and privacy limits. Optional hosted embeddings count against the same global spending admission as LLMs.

## Hybrid retrieval algorithm

1. Validate typed request. Normalize whitespace, language and aliases with bounded length; do not allow user-supplied SQL/tsquery. Extract known filter enums deterministically where available; the agent can propose filters but cannot bypass them.
2. Select active, licensed, published documents of the requested owner type. Apply destination/country/category/theme filters and geographic bounds to both branches. Radius uses bounding box then haversine; missing coordinates exclude radius/planning results. Empty filters must not silently expand a London request worldwide.
3. Lexical branch: parameterized `websearch_to_tsquery` and weighted full-text ranking, plus safe exact/alias-name match. Return top 50 chunks.
4. Vector branch: exact cosine nearest neighbors over the same eligible set/profile; top 50 chunks. Missing embedding service yields explicit `lexical_only` mode, not an invented similarity score.
5. Collapse each branch to entity rank by its best matching chunk. Fuse unique entity ranks with `RRF(entity) = 1/(60 + lexical_rank) + 1/(60 + vector_rank)` for present branches. Exact-name boost may break ties, never override mandatory filters. Use deterministic UUID tie-break for reproducibility.
6. Return top 10 entities by default, maximum 20, with up to two evidence chunks/entity and a 6,000-token total evidence ceiling. Apply modest deterministic category diversity only for exploratory requests; explicit named-site search should preserve identity priority. Log ranking mode/profile and normalized scores without exposing raw private queries by default.

RRF scores are ranking values, not confidence probabilities. There is no universal vector similarity cutoff. Calibrate a minimum relevance/abstention threshold on the evaluation set; if evidence is weak, return fewer results and explain the limitation. Broaden filters only when the user agrees or when an explicitly optional preference is disclosed as relaxed.

Start without LLM query expansion or reranking. Support compound interest queries through semantic overview content and FTS aliases. Add a cross-encoder or separate facet subqueries only if measured recall misses important examples and CPU/cost gates permit. Negation such as “no art museums” should become an explicit exclusion, not be left to cosine similarity.

## Approximate indexing and growth

Exact search is the correctness baseline for the small launch catalogue. Use EXPLAIN and representative filtered workloads before adding HNSW. Approximate vector filtering can underfill results; evaluate candidate overfetch/iterative scanning supported by the pinned pgvector version and compare filtered recall with exact results. Keep an exact fallback for narrow filters and small sets. Follow [pgvector's indexing guidance](https://github.com/pgvector/pgvector) rather than assuming nearest-neighbor indexes automatically preserve filtered recall.

No PostGIS, dedicated search service, external vector store or GPU is necessary initially. The planned 150+ London places and about 20 destinations fit comfortably in a small relational catalogue; measure actual document count and memory as coverage grows.

## Answer grounding

Tool outputs carry entity IDs and citation IDs with evidence. The agent can explain “matches your interest in military history” only if supporting evidence is present. Postvalidation rejects unknown place IDs, missing citations for historical assertions, fabricated coordinates and visiting claims absent from the fact bundle. Citation existence alone is insufficient: sample entailment in evaluation, and limit the model to evidence-backed summaries. On evidence conflict show both scope/time labels or abstain.

The normal user answer contains concise reasons plus inspectable sources, not a dump of every retrieved chunk. Keep live visiting facts in a separate envelope so old cultural evidence cannot be mistaken for current operations.

## Tests and evaluation

Use a versioned 40-query set with human relevance labels, hard negatives, aliases, rare themes, multiple interests, exclusions, ambiguous London entities and similar-city prompts. Human labels reference automatically ingested IDs and published evidence, never add production facts. Split tuning and held-out cases to avoid tuning solely to the three example prompts.

Measure entity Recall@10 (target >=0.85), nDCG@10 (target >=0.75), destination recommendation relevance, citation entailment on a 30-answer sample (target >=0.95), duplicate rate, filter correctness (100%), abstention behavior and p95 latency (<1 second on representative VPS). Targets are provisional launch gates. Report dataset size/version and uncertainty rather than treating a tiny benchmark as universal quality.

Compare lexical-only, vector-only and hybrid baselines. Require hybrid to improve held-out nDCG over lexical-only by at least 0.05, or document measured justification for simpler retrieval. PostgreSQL integration tests cover correct joins, metadata/radius filters, null coordinates, stale vectors, model isolation, aliases and deterministic tie handling. Local embedding contract tests verify dimensions, normalized output and reproducible similarity ordering. No relevance score or test result is claimed achieved in Phase 0.
