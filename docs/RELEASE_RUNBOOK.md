# Release, backup and recovery runbook

Batch 5 prepares these files and verifies them locally. **Do not execute the public-launch steps until Batch 6 is approved.** API providers remain placeholders. This runbook targets one Linux Docker Compose host; it does not select or provision AWS/GCP/Azure.

## Build and review

From the repository root, on the development/build machine:

```sh
python scripts/release_checks.py
cd frontend
npm ci
npm audit --audit-level=high
npm test
npm run build
npm run format:check
cd ..
docker build -f deploy/Dockerfile --target api -t travel-api:reviewed .
docker build -f deploy/Dockerfile --target operations -t travel-ops:reviewed .
docker build -f deploy/Dockerfile --target web -t travel-web:reviewed .
docker run --rm --network none -e PUBLIC_HOST=release.example.invalid --entrypoint caddy travel-web:reviewed validate --config /etc/caddy/Caddyfile --adapter caddyfile
```

Record the three image IDs/digests, source revision and dirty-source diff if applicable, lockfile hashes, schema revision and test results together. Never silently reuse mutable tags for a rollback. Transfer reviewed images explicitly after launch approval; this batch did not upload them. `.dockerignore` excludes all private environment files, secrets, archives, tests, reports and model weights. The image includes only app/migrations/public demo and built frontend as applicable. Dependency audits cover known Python/npm advisories; they do not certify OS image vulnerabilities or unknown flaws. Recheck near release time. The prepared GitHub workflow has read-only repository permissions, pinned actions and no deployment step.

## Private configuration and first database

1. Use `deploy/production.env.example` as the nonsecret configuration template. Copy to ignored `.local/production.env`. Set image IDs/digests, exact HTTPS origin/hostname, dedicated nonoverlapping proxy subnet, existing verified model volume, private absolute secret/backup directories. Keep the origin's port if nondefault. Build-time credentials are never required.
2. Create a **new** private directory with `python scripts/create_release_secrets.py --directory /srv/travel/secrets`. It refuses an existing directory. Seven separate random secret files plus one Turnstile placeholder file are generated without printing their contents. These do not reuse the development `.env` credentials. On Linux set that directory and its eight files to UID/GID `10001:10001`, directory mode `0700`, file mode `0600`; do the same for the backup directory. Do not recursively change ownership of unrelated paths. Docker Compose bind-mounted secrets preserve host ownership; its `mode` option alone cannot fix an unreadable host file. Windows additionally needs a restricted user ACL; POSIX chmod is not a Windows ACL guarantee.
3. Securely escrow the **backup key separately** from encrypted archives and from the host. Keep recovery credentials in a protected offline store. Loss of the key makes backups unrecoverable. Neither Git nor a Docker volume on the same server is an off-machine backup.
4. Prepopulate and verify the existing model directory/manifest off-server, then mount it read-only at `/models/bge-small`. Release startup does not download embeddings. Do not automatically recollect sources or activate providers as part of deployment.
5. On an approved fresh deployment, define a shell helper using only nonsecret paths:

```sh
release() {
  docker compose --env-file /srv/travel/.local/production.env -p travel \
    -f /srv/travel/deploy/compose.production.yaml "$@"
}
release up -d --wait db
release --profile operations run --rm ops initialize
release --profile operations run --rm ops migrate
```

`initialize` requires an empty target; existing roles must have the expected restricted flags, no memberships and matching credentials. It never silently rotates passwords. It precreates pgvector and owned schemas. `migrate` uses the migration role, then applies runtime grants. To restore an existing deployment, use the restore procedure instead of migrating an empty database first. Do not start API workers before migrations/restore finish. The later Turnstile addition requires `SECRETS_DIR/turnstile_secret`; keep it `placeholder-not-configured` until activation. Its public site key goes in `TURNSTILE_SITE_KEY`. See [Turnstile setup](TURNSTILE.md).

The runtime role has selected application writes and read-only cultural catalogue access; backup has SELECT only. Ledger and itinerary versions are append-only for runtime. No runtime DDL, superuser, CREATEDB, CREATEROLE or BYPASSRLS is granted. This is defense in depth, not a replacement for ownership checks. The operations profile alone mounts administrator/migration/backup credentials and encryption key. Treat Docker access as host-administrator access.

## Approved launch and rollback procedure (pending Batch 6)

Open only SSH from an operator network and Caddy ports 80/443 in the future host firewall/security group. Database/API ports must remain unpublished. Review the real hostname/DNS and ACME behavior, then use `release up -d --wait api caddy`. Verify HTTPS, readiness, exact allowed Origin, secure session cookie, no public docs/environment files, source-backed search, save/reload, mutation approval and SSE before public access. There is no CDN/load-balancer hop in the trusted-proxy design. Adding one requires a new proxy/IP trust review. Caddy access/request-error logs are disabled to avoid paths/cookies in raw logs; structured application telemetry and rotated service logs remain local.

Keep the previous reviewed image IDs and compatible schema checkpoint. For this batch there is no schema change: stop/drain API, replace only its image ID, start and verify. If a future release changes schema incompatibly, restore into a **new empty database/volume** and switch connection secrets after verification. Never run destructive downgrade commands or restore over the existing volume as an automatic rollback. Keep both old data and its encrypted backup until the replacement is accepted.

At 2 GiB RAM, caps reserve 1408 MiB for API/DB/proxy; one maintenance job adds 192 MiB. Run backups/migrations off peak, avoid simultaneous jobs, build elsewhere and monitor free memory/disk/OOMs. Local measurements are not proof of a particular cloud VM's performance or monthly cost. Batch 6 must price VM, disk, IPv4, backup storage, egress and tax within the requested $25/month hosting budget before provisioning.

## Pre-launch: legal build, host hardening, erasure and monitoring

Prepared in [Batch 6 preparation](BATCH_6_PREP.md); install during the approved deployment only.

1. Build the frontend with `VITE_OPERATOR_NAME`, `VITE_OPERATOR_CONTACT`, `VITE_OPERATOR_JURISDICTION` and `VITE_LEGAL_EFFECTIVE_DATE` set, then run `python scripts/release_checks.py --launch`. It must pass before the web image is built. Have the legal text reviewed first.
2. Host, before Docker is started: create a non-root sudo user with an SSH key, install `deploy/host/sshd-travel.conf` as `/etc/ssh/sshd_config.d/99-travel.conf`, then run `sshd -t` and test a second login before closing the first. Install `deploy/host/20auto-upgrades` (with `unattended-upgrades`) and `deploy/host/docker-daemon.json` as `/etc/docker/daemon.json`. Run `sh deploy/host/firewall.sh <your-ip>/32`.
3. After migration: run `release --profile operations run --rm ops purge` and `... ops check` once by hand. Both must print JSON without `MAINTENANCE_FAILED`. Then install the purge and monitor units following [Monitoring](MONITORING.md) and test that alerts are delivered.

## Monthly catalogue refresh

`deploy/refresh.sh` (installed as `travel-refresh.{service,timer}` during an approved deployment) takes an encrypted backup, then runs the `catalogue` service: Wikimedia ingestion under the migration role, followed by the frozen retrieval gates. Set `WIKIMEDIA_USER_AGENT` with a real contact and `CATALOGUE_REPORT_DIR` (mode 0700, UID 10001) in `production.env`. Run it once by hand, check `catalogue-status.json`, then set `CATALOGUE_REQUIRED=true` in `monitor.env`. If the gates fail, read the retrieval report beside the status file. If the catalogue is degraded, restore the pre-refresh backup into a new database as below. Details: [Batch 7](BATCH_7.md).

## Backup and restore

For an initialized database with runtime grants:

```sh
release --profile operations run --rm ops backup --archive /backups/travel-UNIQUE-UTC-TIMESTAMP.ctpb
```

Archives use a versioned AES-256-GCM envelope around a PostgreSQL custom dump, bounded to 512 MiB. Encryption streams without a plaintext dump file. Wrong keys, corruption, truncation and oversized archives fail before any restore connection. Publication refuses replacement and removes only its own partial file on failure. Dump/restore subprocesses have a 180-second watchdog, connection timeout and bounded post-stream waits. Nonempty targets are refused; no `--clean` or destructive overwrite exists. Maintenance failures expose only operation and exception type; do not send raw database errors, SQL or URLs to public logs.

Restore to a **new** empty target database/cluster with separately mounted admin/role URLs and a copy of the encrypted archive plus its correct key:

```sh
# Configure this release invocation to the new target, never the running volume.
release --profile operations run --rm ops initialize
release --profile operations run --rm ops restore --archive /backups/travel-UNIQUE-UTC-TIMESTAMP.ctpb
```

Restore authenticates the full encrypted file into a private encrypted snapshot before writing, skips administrator-owned schema/extension TOC entries, restores under the migration role in one transaction and reapplies grants. It disables any restored live switch; Compose also fixes `ALLOW_LIVE=false`. Missing live-switch rows already fail closed. Compare schema, table counts/fingerprints, source provenance, itinerary versions and accounting/checkpoint rows before cutover. Restart recovery conservatively settles unfinished dispatched exposure and does not replay external calls; existing accounting/recovery regression tests remain required. In-flight nondispatched leases may settle at maximum exposure by design.

Batch 5 performed a real read-only source dump, encrypted restoration into an isolated database, and a second backup using the restricted backup role followed by restore into another empty database. All 37 table fingerprints matched. That small local restore time does not include acquiring a new machine, restoring images/models/credentials, DNS changes or offsite transfer.

**Offsite copies, retention and the restore drill are now in [Backups](BACKUPS.md):** `deploy/offsite.py` with `travel-offsite.{service,timer}`, and 30-day retention that only deletes archives verified offsite. The paragraph below is the Batch 5 baseline.

`deploy/backup.sh` and `deploy/systemd/travel-backup.{service,timer}` are **uninstalled templates** for a daily UTC backup, with no automatic archive deletion. After Batch 6 approval, set executable mode on the reviewed shell script, install the units, configure failure alerts and an authenticated off-machine archive destination, then verify a restore before enabling the timer. A daily timer alone does not establish RPO: alert if the latest successful off-machine backup is over 24 hours old. Review a retention schedule and encrypted transfer provider before implementing deletion; preserve at least one verified restore point. Never delete arbitrary files or Docker volumes to make space. Test recovery monthly and after schema/key changes.

## Repeat the isolated local rehearsal

Use backend Python with locked embeddings/operations extras; build the frontend and three release images first. The existing development app must be running for the read-only source dump/model-volume discovery:

```sh
python scripts/rehearse_release.py prepare
python scripts/rehearse_release.py initialize
python scripts/rehearse_release.py restore
python scripts/rehearse_release.py start
```

The helper refuses to replace existing rehearsal state, binds only localhost ports 18080/18443 and uses a separate tmpfs DB. Keep `.local/batch5-rehearsal` private. Never use its compose override on a persistent deployment. Export the rehearsal public CA certificate to that directory for Python TLS verification; do not install its root into the OS trust store. `scripts/verify_release_http.py` verifies against that CA. Run `npm exec playwright test -- --config playwright.release.config.ts` from frontend for the dedicated HTTPS browser checks (only that test context ignores certificate errors). Database/migration drill scripts are mounted read-only into the operations image; they create new `_test` databases, never overwrite existing data, and must run only within this isolated rehearsal project. Stop it with `python scripts/rehearse_release.py stop`; the existing app on port 8000 is unaffected. Preserve encrypted archives/keys until deliberately reviewed; the tmpfs databases disappear when their container stops.
