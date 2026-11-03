# Catalogue and search evaluation evidence

Phase 4 evidence: [implementation/status](../PHASE_4.md), `phase4-verification.json`, `phase4-http-smoke.json` and `phase4-openapi.json`. The suite passed 157 tests, including synthetic provider contracts; actual HTTP checks exercised only local tools. All external providers remain unsupported with placeholders. There were no paid calls or credentialed provider smoke tests. Static catalogue demos are in `backend/data/demo/scenarios.json`; no private session identifiers are included in the exported verification artifacts.

Phase 3 search evidence includes [readable query labels](PHASE_3_QUERY_REVIEW.md), `phase3-queries-v1.json`, `phase3-results-v1.json`, `phase3-http-smoke.json`, `phase3-verification.json` and generated `phase3-openapi.json`. See [Phase 3](../PHASE_3.md) for measured relevance/latency, commands and limitations. Labels are assistant-reviewed and prepared for the user's later review, as authorized; no independent human judgment is claimed.

`phase2-catalogue.json` contains published coverage, the qualitative review outcome and the exact deterministic 30-record sample with source revision and attribution manifests. See [review annotations](../PHASE_2_QUALITY_REVIEW.md) and [verification notes](../PHASE_2.md) for criteria and limitations.

`phase2-runs.json` records measured live-import, local-template-rebuild, incremental-repeat and empty-database snapshot-replay counters, plus the final integrity/privacy audit and regression result. Empty-database replay uses automatically collected saved revisions, not another live discovery or hand-entered POI list. A local rebuild does not discover coverage; its completeness field is explicitly marked inapplicable.

Wikidata structured facts credit Wikidata contributors under CC0. Wikipedia-derived excerpts credit Wikipedia contributors under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Each sample entry retains the specific article revision, history, licence and modification notices; preserve these when copying or displaying the text. Excerpts have been shortened and chunked. Embeddings are stored locally in PostgreSQL and are not included in these JSON exports. No operator email or environment secrets are included.


Batch 3 uses [56 frozen queries](batch3-queries-v2.json), a [source-linked review table](BATCH_3_QUERY_REVIEW.md), [enforced final results](batch3-results-v2.json), [rebuild evidence](batch3-rebuild.json) and [sanitized verification](batch3-verification.json). The original Phase 3 dataset/report remain unchanged. The initial context300 trial is retained with its original-slice regression failure. Labels remain assistant-reviewed, with independent human review pending. Current commands and limitations are in [Batch 3](../BATCH_3.md).


Batch 4 preserves Batch 3 labels/baseline and adds [controlled retrieval results](batch4-retrieval-results.json), the [failed concurrent trial](batch4-retrieval-concurrent-trial.json), [actual cache smoke](batch4-cache-smoke.json), [sanitized telemetry aggregates](batch4-telemetry-summary.json), [API contract](batch4-openapi.json) and [verification](batch4-verification.json). Raw operational logs/UUIDs remain ignored in `.local`. See [Batch 4](../BATCH_4.md).

Batch 5: `batch5-verification.json` records local release/TLS/resource-cap/restore evidence; `batch5-https.png` shows the synthetic HTTPS browser journey. Private archives, keys and raw operational logs remain ignored under `.local`. No public deployment or live-provider verification is claimed.

Turnstile: `turnstile-openapi.json` is the current API snapshot including the proof header; `turnstile-verification.json` records placeholder-only, mocked verification evidence. Historical schemas remain unchanged.

Gemini: `gemini-verification.json` records server-selectable Gemini/Mistral support and synthetic provider/real-PostgreSQL tests. Public request contracts still match `turnstile-openapi.json`; no historical snapshot was overwritten.
