# Batch 7: local readiness

On 3 November 2026 the user approved Batch 7. It covers:
- a gated catalogue refresh;
- browser journeys against the local release stack;
- CI fixes;
- the Batch 4 concurrent-latency investigation.

Nothing was deployed. No real keys, no installed timers, `ALLOW_LIVE=false`, no commit or push. Schema remains `0006_execution`; no migration was needed.

## Search latency: root cause found and fixed

Batch 4 recorded a failed concurrent latency trial and attributed it to overlap with other work. Profiling the release stack, with its CPU caps, against the real catalogue found the main cause in the search eligibility SQL.

- **What was slow.** Each search runs the eligibility check twice, once for the lexical query and once for the vector query. Inside it, the manifest-permission `NOT EXISTS` used a `LEFT JOIN` with `IS DISTINCT FROM`. PostgreSQL planned this as a sequential scan of all 1,267 `source_records` **for each of the 683 documents**. That took about 210 ms of a 240 ms eligibility query, on a database capped at 0.75 CPU. A first rewrite as a correlated `NOT EXISTS` was planned the same way, because `IS NOT DISTINCT FROM` cannot use an index.
- **The fix** (`app/search.py`). A scalar subquery does one primary-key lookup per manifest entry, so a missing source or any NULL field fails closed. The old form let a source with a NULL licence or status through, so the new one is slightly **stricter**. The comparison below found no record affected by that difference.
- **Behaviour unchanged.** The eligible document IDs are identical for five request shapes: plain, category filter, radius, destination search, and coverage filter. All **168 benchmark retrievals return identical rankings**, with an equal corpus hash and unchanged nDCG/recall/MRR.

| Measurement (release stack, current catalogue) | Before | After |
| --- | --- | --- |
| Eligibility query, main place search | 191 ms | **29 ms** |
| Benchmark hybrid p95, all 56 cases | 521 ms | **97 ms** |
| API search, inside the Docker network, one client (p50 / p95) | 415 / 498 ms | **93 / 134 ms** |
| Two concurrent clients (p95 / max) | 942 / 984 ms | **198 / 230 ms** |
| Burst of 8 simultaneous requests: admitted p95 / time to "busy" 429 | 897 / 175 ms | **342 / 138 ms** |
| Through Caddy and HTTPS from Windows, one client (p95) | 502 ms | **101 ms** |

**Design behaviour confirmed.** At most 2 searches run at once. A burst of 8 gets about 2 served and the rest an immediate `429`. Refusals are not queued.

**Client artifact, not a server problem.** A few HTTPS requests from Windows took about 2.1 s. The cause is `localhost` resolving to IPv6 `::1` first: Docker Desktop refuses that after about 2 s, then the client falls back to IPv4. A direct connect to `127.0.0.1` takes under 1 ms. Internet clients are unaffected.

**Remaining limits.**
- This is a single-machine local measurement, not proof of a VPS's performance.
- The p95 under 60 s for complete plans with a real model, and the 10-submission concurrency gate, remain Batch 8 work: they need real model calls.

## Catalogue refresh

`app/catalogue_refresh.py`, `deploy/refresh.sh` and `travel-refresh.{service,timer}` (uninstalled templates; monthly, at 04:30 UTC on the 1st).

1. **Backup first.** `refresh.sh` takes an encrypted backup (`ops backup`). It is the restore point, and it is copied offsite.
2. **Ingestion.** The `catalogue` Compose service runs `app.ingestion.cli run` under the migration role. The runtime role cannot write the catalogue. This is the only release job with internet access (a separate `egress` network). It holds no backup key or runtime secret.
3. **Gates.** The frozen 56-query retrieval benchmark, now copied into the operations image, is re-measured. A run that fails **only** on latency is retried once.
4. **Status.** `catalogue-status.json` records the outcome as counts, booleans and gate failure names; no titles, URLs or credentials. The monitor's new `catalogue_refresh` check warns on a failed refresh, a missing status, or more than 40 days since the last passing refresh.

**Why the gates run after publishing, not before.** Ingestion publishes record by record into the live catalogue, and each record is still checked for licence, depth and evidence. Gating before publication would mean ingesting into a second full copy of the catalogue database. On a 2 GB host that costs more than it protects. If the gates fail after a refresh:
- read the retrieval report next to the status file;
- run `revalidate`;
- if the catalogue is really degraded, restore the pre-refresh backup into a **new** database (see the runbook). Trips saved since the refresh would be lost, which is why it runs at a quiet hour.

**Other details.**
- **Wikimedia User-Agent.** Wikimedia's policy requires a contactable User-Agent, and the ingestion CLI checks it even in rebuild mode. The job refuses to start without `WIKIMEDIA_USER_AGENT` containing a contact URL or email. A placeholder `replace-with…` value is rejected.
- **Exit code 2.** The CLI uses it both for argument errors and for a failed count gate after records were published. The job treats it as "published, measure the gates" only when an ingestion report exists.
- **Memory.** Peak 264–390 MiB measured, so the limit is 512 MiB (`CATALOGUE_MEMORY`). The refresh runs after the backup, never at the same time.

## Missing deployment templates (found and fixed)

`.gitignore`'s `*.env.*` rule silently excluded `deploy/monitor.env.example` and `deploy/offsite.env.example`, so **commit `0d87564` does not contain them**, although the docs say to copy them. A `!deploy/*.env.example` exception and two secret-scanner allowlist entries fix this. Both files are placeholder-only and pass the secret scan.

## CI

The workflow has run on GitHub after the user's push, but the repository is private, so its result is not visible here. Each step was instead run locally the way CI runs it:

| Step | Local result |
| --- | --- |
| Secret checks | Passed (290 files) |
| Host scripts with real rclone (Ubuntu 24.04 container, apt rclone 1.60.1) | 15 deploy tests passed; `apt-get update` added before the install |
| Backend `ruff check` / `ruff format --check` in the test container | **Failed in CI's form**: the image runs as `travel` and cannot create `/app/.ruff_cache`. Fixed with `--no-cache`; both pass |
| Backend mypy (`--cache-dir=/tmp/mypy`) | Passed, 58 files. A local failure was only Git Bash rewriting `/tmp` into a Windows path |
| Backend pytest against disposable PostgreSQL | **493 passed** |
| Locked runtime dependency audit (`uv export` + `pip-audit`, in a container) | No known vulnerabilities |
| `npm audit --audit-level=high` | Passed; 3 moderate findings in the dev-only `openapi-typescript` type generator |
| Frontend tests / build / format | 43 passed; build ok; Prettier clean |
| Browser subset (CI grep) | 6 passed, 2 viewport duplicates skipped by design |
| Release image build and Caddy validation | Images built; `Valid configuration` |
| Pinned toolchain | Python 3.12.15 and Node 24.22.1 exist in the setup actions' manifests |

If the GitHub run shows something else, it needs the actual log.

## Browser journeys (HTTPS release stack, restricted roles, current images)

All **4 passed**:
- discovery → save → review → edit → reload;
- the static demo with the API blocked;
- **new:** the legal pages served at `/privacy`, `/terms` and `/credits` with no API request and no console errors, followed by **Delete my data** on the real stack. The session is revoked, the stored IDs are cleared, and the trip is gone after reload;
- the saved session and revision surviving a **real API container restart**.

The tests overwrite three historical evidence screenshots, which were restored afterwards.

## Other verification

- New `tests/test_catalogue_refresh.py`, 7 tests:
  - contact User-Agent required in both modes;
  - ingestion then gates, with a psycopg URL and no report text in the status;
  - latency-only retry versus a quality failure;
  - ingestion failure, and count-gate exit 2;
  - a usage-error exit 2 with no report;
  - a missing evaluation report fails closed;
  - the status file contains no credential.
- New monitor test for `catalogue_refresh`.
- The refresh was rehearsed in rebuild mode (no network) on the restricted-role stack: ingestion 10 s, **all retrieval gates passed**, before and after the search fix.
- Ruff and strict mypy passed (backend venv and the deploy scripts).

## Not verified

- A real `run` against Wikimedia. It needs the operator's real contact in the User-Agent. Rebuild mode exercised everything except the network fetch and the egress network.
- The systemd units on a real host.
- The GitHub Actions result itself.
- Performance on the actual VPS.
