# Batch 6 preparation: legal, security, monitoring

On 3 November 2026 the user approved the **pre-deployment part of Batch 6 only**. Nothing was deployed: no VPS, DNS, cloud account, installed timer, real key or `ALLOW_LIVE=true`. Offsite backup transport was first deferred by the user, then approved and built the same day; see [Backups](BACKUPS.md). No commit or push. Schema remains `0006_execution`; no migration was needed.

## Legal

- **Pages.** `/privacy.html`, `/terms.html` and `/credits.html` are separate static Vite pages (`frontend/src/legal.ts`, `LegalPage.tsx`). They make no API, cookie or third-party request, so they still load when the API is down. Caddy also serves them at `/privacy`, `/terms` and `/credits`. The app footer links to them.
- **Text matches the code.** Each statement in the privacy notice was checked against the current implementation:
  - session cookie and browser storage;
  - the hashed `/24` and `/56` network prefix with a weekly key;
  - logs without IP addresses or content;
  - retention of 30 days for messages and 7 days for run payloads;
  - every external recipient the code can contact.

  A test fails if one of those recipients is missing from the notice. **Update the text whenever this behaviour changes.**
- **Operator identity** comes from build variables: `VITE_OPERATOR_NAME`, `VITE_OPERATOR_CONTACT`, `VITE_OPERATOR_JURISDICTION` and `VITE_LEGAL_EFFECTIVE_DATE`. Until all four are set, the pages show `OPERATOR-NOT-CONFIGURED`. `python scripts/release_checks.py --launch` fails if that marker is in `frontend/dist`. Verified both ways: a fully configured build passes, a partly configured build fails.
- **"Delete my data"** in the footer asks for confirmation, then calls the existing `DELETE /api/v1/session` and clears the browser's stored IDs.
- **Erasure job.** This closes a real gap. Revoking or expiring a session used to delete only runs, messages and checkpoints; **saved itineraries, versions, proposals, reviews, drafts and sessions were never deleted**. The runtime role cannot delete append-only versions. `python -m app.release_ops purge` (`app/erasure.py`) now runs as the migration role:
  - it erases all owned content of revoked or expired principals once the API janitor has removed their runs;
  - it deletes proposals that expired more than a day ago;
  - the opaque principal row stays, because accounting reservations reference it.

  `deploy/purge.sh` and the `travel-purge` timer (every 6 hours) are uninstalled templates. Monitoring flags a backlog older than 48 h.
- **Not legal advice.** The text is a careful template based on the implementation. Before launch, have someone qualified for your jurisdiction review it, especially the GDPR legal bases, the liability wording and the governing law.
- **Gemini terms.** Before enabling Gemini, confirm it runs on a paid tier whose terms do not use prompts for model improvement. Otherwise the statement "we do not use your content to train models" would be wrong for that provider.

## Security

- **Session rate limit.** `POST /api/v1/sessions` is now limited to 10 new sessions per minute per client address (`SESSION_LIMIT`, 429). Reusing a valid cookie is not limited. Before this, a script could create unlimited principal and session rows.
- **Save rate limit.** `POST /api/v1/itineraries` (save) now goes through the same per-address planning limit as proposals and edits.
- **API docs hidden.** With `APP_ENV=production` the app no longer serves `/docs`, `/redoc` or `/openapi.json`. Before, only Caddy hid them. Development and the schema export are unchanged.
- **Host hardening templates** (`deploy/host/`, uninstalled):
  - SSH: key-only, no root login, no password or keyboard-interactive login, no agent, X11 or remote forwarding;
  - `ufw` script: SSH only from the operator CIDR, public 80/443; it refuses `0.0.0.0/0`;
  - Docker daemon: log caps, `live-restore`, `no-new-privileges`;
  - automatic daily security updates.

  Docker-published ports bypass `ufw`; only Caddy publishes ports, which keeps that safe.
- **Already in place from Batch 5**, re-reviewed and unchanged: CSP and other security headers, Origin and CSRF checks, secure cookies, restricted database roles, a fixed allowlist of outbound endpoints, request size limits, a forwarded-header trust boundary.
- **HSTS** stays at `max-age=86400` for the first launch. Raise it to `31536000` once HTTPS on the real domain is verified.

## Monitoring

See [Monitoring](MONITORING.md). There is a host monitor (`deploy/monitor.py`, every 5 minutes) and read-only database checks (`release_ops check`, backup role). Alerts go to an HTTPS webhook (ntfy/Slack/Discord) when a status changes, with a 6-hour reminder and a recovery message. An optional heartbeat dead-man switch covers the case where the whole server is down.

## Verification on 3 November 2026

| Check | Result |
| --- | --- |
| Full backend suite, disposable PostgreSQL (`docker compose --profile test run --rm test pytest`) | **486 passed** (480 earlier and 6 new) |
| New backend tests (`tests/test_privacy_ops.py`) | erasure scope and waiting for run cleanup; expired proposals; database checks expose counts only; CLI JSON leaks no URL or credential; session limit; production docs hidden |
| Ruff lint/format and strict mypy (backend venv; the container's cache directory was not writable) | Passed; 57 app modules, plus `deploy/monitor.py` |
| Monitor unit tests (`deploy/tests`) | **7 passed**: thresholds, container states, backup age, alert, reminder and recovery transitions, failed-delivery retry, secret not in message, TLS date parsing |
| Frontend Vitest / typecheck / build / Prettier | **43 passed** (38 earlier and 5 new); build emits all four pages |
| Release checks: secret scan and `--launch` gate | Pass with the operator set; fail on the marker; the secret scan passes |
| Shell syntax (`sh -n`) | `backup.sh`, `purge.sh`, `host/firewall.sh` |
| Browser (Vite preview) | Privacy page renders; footer links present; delete confirmation fits at 375 px without horizontal overflow |

The TLS check originally used an email-date parser that cannot read certificate dates, so it would have always reported critical. A test caught it and the code now uses `ssl.cert_time_to_seconds`.

## Not verified / still open

- **Restricted roles: now verified.** During the backup drill, `check` ran under the read-only backup role and `purge` under the migration role on the Batch 5 rehearsal stack. Both worked: 5 ended sessions were flagged, then erased. See [Backups](BACKUPS.md).
- **Templates on a real host.** None of the systemd units, host hardening files or webhook delivery have run on a real host. The Docker daemon `no-new-privileges` default has not been rehearsed with the Postgres image.
- **Browser journeys.** The Playwright journeys were not rerun. They need the full local API stack. The footer change is covered by Vitest only.
- **Earlier open items, unchanged:**
  - Phase 7 quality gates: 20 adversarial conversations, citation entailment, live latency, concurrent and soak tests;
  - provider keys and live smoke tests;
  - offsite backups: built and rehearsed locally ([Backups](BACKUPS.md)); a real storage account is still needed;
  - a catalogue refresh timer;
  - the actual deployment.
