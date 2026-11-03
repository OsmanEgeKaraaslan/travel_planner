# Monitoring and alerting

Prepared on 3 November 2026 and tested locally only. Nothing is installed on a server. Install these files only during an approved deployment, together with the [release runbook](RELEASE_RUNBOOK.md).

## What is watched

`deploy/monitor.py` uses only the Python 3 standard library. A systemd timer runs it on the host every 5 minutes.

| Check | Warn | Critical |
| --- | --- | --- |
| `http_ready`: public `GET /health/ready` through Caddy | — | not 200/`ready`, or no connection |
| `tls_days`: days until the public certificate expires | < 21 | < 7, or the TLS handshake fails |
| `disk:/`, `disk:/var/lib/docker`: fraction used | ≥ 80 % | ≥ 90 % |
| `memory_available`: `MemAvailable / MemTotal` | < 15 % | < 7 % |
| `container:db/api/caddy`: Compose containers | restarted since the last run | missing, not running, unhealthy or OOM-killed |
| `backup_age_hours`: newest `*.ctpb` archive (only when `BACKUP_REQUIRED=true`) | — | older than 26 h, or none |
| `catalogue_refresh`: last monthly refresh status (only when `CATALOGUE_REQUIRED=true`; see [Batch 7](BATCH_7.md)) | failed, missing, or no passing refresh for 40 days | — |
| `offsite_age_hours`: newest archive verified offsite by `offsite.py` (only when `OFFSITE_REQUIRED=true`; see [Backups](BACKUPS.md)) | — | older than 26 h, or none recorded |
| `ops check`: database checks below | per check | per check, or the check itself fails |

`python -m app.release_ops check` runs in the operations container as the **read-only backup role** and returns only counts and ratios:

| Database check | Meaning |
| --- | --- |
| `schema` | `alembic_version` equals the migration head (critical otherwise) |
| `db_connections` | warn at 75 % and critical at 90 % of `max_connections` |
| `spend_day`, `spend_month` | (spent + reserved) / cap of the global budget accounts; warn at 80 %, critical at 95 % |
| `stuck_reservations` | open reservations more than 15 minutes past their lease |
| `failed_runs_hour` | warn when at least 3 runs and 25 % of the last hour's runs failed or were interrupted |
| `erasure_backlog` | ended sessions still holding content more than 48 h later, which means the purge timer is not working |
| `catalogue_age_days` | warn when the newest source record is more than 90 days old |

## Alerts

- **When it alerts.** An alert goes out when a check becomes warn or critical, or moves between them. A problem that stays unresolved is repeated every 6 hours. Recovery sends one "Recovered: …" message. If delivery fails, the previous state is kept, so the next run tries again.
- **Where it sends.** `ALERT_FORMAT` chooses `ntfy` (plain text), `slack`, `discord` or `generic` JSON. Only HTTPS webhooks are accepted. The webhook URL lives in its own secret file (`ALERT_WEBHOOK_FILE`), never in the environment file or in a message.
- **What a message contains.** Check names, numbers and exception type names only. No user content, identifiers, URLs or raw errors.
- **Heartbeat.** `HEARTBEAT_URL_FILE` holds an optional healthchecks.io-compatible ping URL. Every run pings it, and appends `/fail` when anything is critical. This catches the case where the server itself is down and so cannot send alerts. **Configure it**: a monitor running on the server can't report that the server is gone.
- **Outside uptime check.** Also recommended: an external check on `https://<host>/health/ready`, for example from the same heartbeat service or any uptime monitor.

## Logs

- **Containers.** Each container keeps at most 2 × 5 MB of JSON logs (Compose), and the Docker daemon template caps other containers at 3 × 10 MB.
- **Monitor output.** One JSON summary per run, written to journald (`journalctl -u travel-monitor`). Set journald's `MaxRetentionSec=14day` if you need the documented 14-day limit.
- **Caddy.** Access and error logs stay disabled.
- **Application.** Structured spans contain request IDs, routes, status codes and durations, but no IP addresses, cookies, message text or search queries (see [Batch 4](BATCH_4.md)).

## Install (during an approved deployment)

```sh
sudo install -m 0600 deploy/monitor.env.example /srv/travel/.local/monitor.env   # then edit
sudo sh -c 'printf %s "https://ntfy.sh/<private-topic>" > /srv/travel/secrets/alert_webhook'
sudo sh -c 'printf %s "https://hc-ping.com/<uuid>" > /srv/travel/secrets/heartbeat_url'
sudo chmod 0600 /srv/travel/secrets/alert_webhook /srv/travel/secrets/heartbeat_url
sudo cp deploy/systemd/travel-monitor.* deploy/systemd/travel-purge.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start travel-monitor.service && journalctl -u travel-monitor -n 5
sudo systemctl enable --now travel-monitor.timer travel-purge.timer
```

To test that alerts are actually delivered, stop the API briefly during the rehearsal (`release stop api`). Confirm one critical alert arrives, then a recovery message after `release start api`. Keep `BACKUP_REQUIRED=false` and `OFFSITE_REQUIRED=false` until the backup and offsite timers are installed and a restore drill has passed ([Backups](BACKUPS.md)), then switch both to `true`.

## Limits

- Not run on a real host: the systemd units, the Docker inspection, the TLS probe against a real certificate and webhook delivery are all untested. The logic is unit-tested with stubs.
- The monitor runs as root because it needs Docker access, and Docker access is equivalent to root anyway.
- There is no metrics history or dashboard, only current status and alerts. Add a hosted service later only with explicit approval.
- No spending alert reaches provider dashboards. The app's own ledger is the source, and provider invoices still need manual review.
