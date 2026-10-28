# Deployment and operations

Proposed topology, not a deployed environment. One Linux VPS with Docker Compose; start with 2 vCPU, 4 GB RAM and 40 GB SSD, then measure memory/latency during Phase 7. Local embedding startup/inference and ingestion may require more memory; benchmark before committing to a host. No Kubernetes, managed database, GPU or dedicated search server.

## Compose topology

| Service/job | Responsibility | Network/storage |
| --- | --- | --- |
| `caddy` | Automatic HTTPS, built React assets, SPA fallback, `/api/*` reverse proxy | Exposes 80/443 only; persistent certificate/config volumes |
| `api` | FastAPI, one worker, bounded in-process runs, local embedding queries | Internal network, non-root, read-only image plus bounded temporary/cache volume; no public port |
| `db` | Supported PostgreSQL version with compatible pinned pgvector | Internal network only; persistent data volume; resource limits |
| `migrate` one-off | Alembic upgrade and separately controlled checkpoint setup | Maintenance role; completes before new API starts |
| `ingest` one-off profile | Same Python image with CLI, source discovery/refresh/embeddings | Triggered by host systemd timer; single DB advisory lock; bounded resources |
| Backup/cleanup jobs | Consistent backup, retention and accounting reconciliation | Restricted private destination; no public listener |

Multi-stage frontend build copies static assets into the Caddy image. Caddy must route API errors to API responses rather than SPA index.html. Disable response buffering for SSE, set a stream timeout above the 90-second run deadline, use heartbeat comments and cap per-session SSE connections. Caddy's global static referrer policy must preserve the origin for configured map tiles while avoiding private path/query leakage (e.g. strict-origin-when-cross-origin).

Container resource ceilings should leave database/OS headroom: benchmark proposed DB 1 GB, API 1.5 GB, Caddy 128 MB, remaining headroom for system and maintenance. Ingestion runs sequentially off peak with reduced embedding batch size; do not launch a memory-heavy PBF process alongside peak AI use. These are initial allocation targets, not measured footprints.

## Configuration and credentials

Document an `.env.example` in Phase 1 with placeholder names only: database connection, cookie/CSRF secret, allowed origin, app contact User-Agent, feature flags, model/profile IDs, prices/caps, provider keys and timeouts. Store actual secrets outside Git with restrictive file permissions or Compose secret mounts. Runtime cannot expose or edit secrets through the agent.

Separate migration and application database roles. Checkpointer maintenance uses its supported setup with only the needed schema permissions, then runtime has CRUD access. No public database or administrative dashboard. SSH key access and host firewall allow SSH from restricted sources where practical and HTTPS publicly. Keep OS/images patched, rotate leaked keys immediately and track dependency updates.

No credentials have been created in Phase 0. Required account inventory and provider gating are in [Sources and licensing](DATA_SOURCES_AND_LICENSING.md).

## Release procedure

1. Build immutable version-tagged images with locked dependencies; CI runs type/static checks, unit tests and real PostgreSQL integration tests without external network billing.
2. In staging/local Compose, migrate a disposable database, ingest a bounded permitted catalogue, run search/planning/evidence checks and inspect frontend states. Live smoke tests are separate, operator-enabled and budgeted.
3. Before production rollout, take a verified database backup, confirm capacity/secrets, current provider rights/prices and disabled live feature flag. Stop admitting new runs, let active work drain up to the deadline, reconcile interrupted work if shutdown was forced.
4. Apply backward-compatible migrations as a one-off; start new API and static assets. Readiness checks schema version, DB and local model availability; external providers are not called by health probes. Missing optional adapter exposes degraded capability, not universal readiness failure.
5. Check HTTPS, cookies, ownership, SSE, restart persistence, map attribution and demo. Enable one live capability at a time only after its gate and a small metered smoke test pass. Verify the billable kill switch before public access.
6. Roll back images when compatible with schema; for destructive migration failures use restore/forward repair. Never assume downgrading the image undoes a data migration. Record release version and rollback instructions.

Minimal CI can use GitHub Actions later if that repository host is selected; no account/provider-specific CI platform is mandatory. Do not publish deployment files or provision infrastructure before its phase is authorized.

## Backup and recovery

Daily PostgreSQL logical backup including public knowledge, users, ledger and checkpoint schema; capture global roles/extensions configuration separately. Encrypt before copying off-host. Keep 7 daily and 4 weekly backups, with a maximum 30-day personal-data retention horizon. Backup demo manifests, configuration templates and model revision/checksum; rebuild images/model cache rather than backing up public binaries. Certificate volumes can be backed up securely or regenerated.

Initial goals: recovery point <=24 hours, recovery time <=4 hours on a fresh host. Perform a restore drill before launch and monthly thereafter; measure actual time. Recreate compatible PostgreSQL/pgvector, restore roles/schema/data, validate counts/indexes/foreign keys and session/itinerary reads, reconcile unfinished reservations conservatively, then enable API. Do not restore a backup and automatically replay all pending provider calls. A backup file existing is not evidence of successful recovery.

## Operational checks

Structured JSON logs to rotated host-managed files/container logging; no raw chats, secrets or full search payloads. Monitor disk/RAM/DB connections, readiness, search/run latency, provider failures, quota denials, reserved/spent totals, aged reservations and ingestion freshness/coverage. Initial operator status can be a protected CLI and logs rather than a monitoring service. Alerts are durable and thresholded; external notification delivery is configured/tested separately.

Use systemd timers for nightly backup/retention/reconciliation, daily bounded refresh-due work and weekly discovery. Timers invoke one-off Compose jobs and respect locks/deadlines; no hidden background model loops. Retention includes abandoned runs and checkpoints. Limit logs/temp files to prevent disk exhaustion. Catalogue and demo publication are versioned and atomic.

On API/provider outage: stop paid admission if accounting is uncertain, retain owned saved trips, show degraded/live capability flags and offer demo. On DB outage, serve static demo files via Caddy while live APIs return unavailable; any UI session request needed only for live mode must not block demo rendering. On tile outage, preserve list/timeline navigation. On source rights change, disable affected content, invalidate derived documents, rebuild the permitted subset and replace demo artifacts as needed.
