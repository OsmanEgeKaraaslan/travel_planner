# Batch 5: portable release preparation

The approved scope is complete locally; **stop before Batch 6**. No cloud account, hostname, public listener, provider activation, commit or push was created. APIs remain placeholders and `ALLOW_LIVE=false`. Existing uncommitted Batch 4 work is preserved. Schema remains `0006_execution`; public API contracts are unchanged.

## What changed

- `deploy/Dockerfile` builds separate nonroot API, maintenance and Caddy images from an allowlisted build context. Dependencies are locked and base images pinned by digest. Frontend assets are built on the development/build machine, not a small server.
- `deploy/compose.production.yaml` prepares one portable Compose stack: HTTPS proxy, API, PostgreSQL/pgvector, read-only verified model volume, mounted secret files, bounded memory/CPU/pools, rotating logs and graceful shutdown. Database and API publish no host ports. Caddy replaces forwarded client addresses; Uvicorn trusts only its dedicated proxy subnet.
- Separate administrator, migration, runtime and read-only backup credentials. Runtime cannot create tables, alter the catalogue, or rewrite/delete ledger entries or itinerary versions. Migration gets CREATE within this database, not CREATEDB, superuser or role administration. Runtime retains necessary accounting/application writes; this is not row-level security against arbitrary SQL execution.
- `app.release_crypto` and `app.release_ops` implement versioned AES-256-GCM streaming backups. Full archive authentication precedes any restore connection/write. Restore requires an empty destination and restores in one transaction, preserving version/accounting rows and forcing an existing live switch off. No plaintext dump is written to disk. Files are published atomically without overwriting an existing backup; child pipe operations have a 180-second watchdog. Archive size is bounded to 512 MiB.
- Prepared GitHub Actions checks, locked Python/frontend dependency audits, a conservative secret scanner, secret bootstrap, daily backup timer templates, recovery/rollback runbook and repeatable local rehearsal scripts. The workflow is prepared and **has not run on GitHub**.

## Verification on 29 October 2026

| Check | Actual result |
| --- | --- |
| Full current-source backend suite, real disposable PostgreSQL | **421 passed**, 93.26 seconds |
| Final focused mounted-secret/encryption/config checks | **13 passed** |
| Backend Ruff formatting/lint and strict mypy | Passed; 53 application modules |
| Frontend unit tests | **34 passed** |
| TypeScript/build/generated-contract checks | Passed |
| HTTPS Chrome journey | **3 distinct checks passed** across staged runs: actual discovery/save/review/edit/reload with restricted role; API-independent demo; same-owner reload after a real process restart |
| Actual encrypted role-limited backup/restore | All **37 table** counts and ordered row fingerprints match, including ledger/checkpoints/versions |
| Privilege-denial probes | All **5 passed**: runtime DDL/catalogue write/ledger delete/version delete; backup write |
| Fresh migration under restricted migration role | Passed through `0006_execution`, including graph checkpoint migrations |
| HTTPS/hostname/local CA, CSP, private paths, missing assets, CSRF, secure cookie | Passed |
| Actual API outage | Static demo browser passed; health returned controlled 503 JSON |
| Local agent event stream through Caddy | Completed with real SSE and explicit local search; no model call |
| Spoofed X-Forwarded-For burst | 35 requests: **6 successful, 29 bounded 429**, no 5xx |
| Locked runtime Python / frontend audits | **Zero known vulnerabilities** at check time |

The first full regression run exposed a new test's inherited environment; the fixture now isolates it and the full rerun passed. Initial rehearsal failures exposed an unquoted Compose tmpfs value, normal early pipe closure by `pg_restore --list`, missing migration CREATE permission, and internal-network-only proxy port publishing. These were corrected and verified. A later host-only test attempt hit a sandbox temporary-directory permission error; all 13 focused cases passed with a fresh workspace-local temporary directory.

## Capacity evidence and limits

The API/DB/proxy caps are 896/448/64 MiB: **1408 MiB total**, leaving **640 MiB** of a hypothetical 2 GiB host for its OS/Docker. The separate operations profile adds 192 MiB while running; run maintenance off peak. One vCPU API, 0.75 DB and 0.25 proxy are configured; builds are off-server. A warmed ten-request trial measured median **448.54 ms**, p95 **580.01 ms**; the deliberately overloaded burst reached 2934 ms maximum and rate-limited excess work. The sum of observed per-container peaks was about **708 MiB**, with no OOM kill. Rehearsal DB data lives in tmpfs and includes extra drill databases, so these local measurements are not a cloud-machine RAM/disk guarantee or a prolonged soak.

No cloud provider or monthly price is chosen. A single small Linux VM is the intended portable shape; whether AWS, Google Cloud or Azure fits **under $25/month** including disk, IPv4, backups, tax and traffic must be checked when selecting a region/plan in Batch 6. No managed database/load balancer/Redis/hosted telemetry dependency was introduced. Do not treat local caps as proof of a purchased VM's performance.

Public ACME issuance, real DNS, production TLS renewal, off-machine backup transport/retention and host monitoring still require deployment configuration. The daily timer is a template, not an enabled job; a production 24-hour RPO has **not** been achieved. Restore timing is for this small local archive, not a complete disaster-recovery RTO. API keys and live-provider end-to-end behavior remain untested. Independent human relevance labels and the Batch 4 concurrent retrieval latency limitation remain as documented.

See [release and recovery runbook](RELEASE_RUNBOOK.md) and [machine-readable verification](evaluation/batch5-verification.json). Private archive/key/log files remain under ignored `.local/batch5-rehearsal`; keep keys separately from archives before any real deployment.
