# Offsite backups

Built on 3 November 2026 and rehearsed locally only. No storage account, real credential or installed timer exists. Install these files only during an approved deployment, together with the [release runbook](RELEASE_RUNBOOK.md) and [monitoring](MONITORING.md).

## How it works

1. **Daily encrypted backup** (from Batch 5). `travel-backup.timer` runs `deploy/backup.sh` at 03:15 UTC. The operations container dumps the database under the read-only backup role and writes `travel-<UTC timestamp>.ctpb`, encrypted with AES-256-GCM, into the backup directory. No plaintext dump touches disk.
2. **Offsite copy.** When the backup succeeds, systemd starts `travel-offsite.service` (`OnSuccess=`). `travel-offsite.timer` also runs it every hour, so a failed upload is retried.
   - `deploy/offsite.py push` uploads each archive that is not yet recorded as offsite. It uses rclone with `--immutable`, so an existing remote file is never replaced.
   - It then reads the remote size and hash back, and compares them with the size, MD5 and SHA-1 it computed locally. Only a matching copy is recorded in `/var/lib/travel-offsite/state.json`.
   - If the remote cannot report a hash, the push fails (`REQUIRE_HASH=true`).
3. **Retention.** `offsite.py prune` runs after a successful push.
   - It deletes local archives older than `RETENTION_DAYS` (30) **only if they are verified offsite**, and never the newest verified one.
   - Remote copies are deleted by the bucket's lifecycle rule. The server's key cannot delete anything (see below). `REMOTE_PRUNE=true` lets the script delete old remote copies instead, for storage without lifecycle rules. That needs a key with delete rights.
4. **Monitoring.** With `OFFSITE_REQUIRED=true`, the host monitor reads the state file and goes critical when the newest verified offsite archive is more than 26 hours old. That catches a failed backup as well as a failed upload. A full restore drill is the only real proof that recovery works; do one monthly.

The backup key never leaves the server and is not needed by `offsite.py`. The storage provider only ever receives ciphertext. Filenames reveal backup times and sizes, nothing else.

## Choosing storage

Any rclone backend that reports MD5 or SHA-1 works. Two that fit the budget:

| Option | Rough cost here | Delete protection |
| --- | --- | --- |
| **Backblaze B2** (recommended) | ~$6 per TB-month; this database is megabytes, so cents | An application key limited to one bucket **without `deleteFiles`**; a lifecycle rule removes old versions |
| S3-compatible (Hetzner Object Storage, Cloudflare R2, …) | Similar or a small monthly minimum | Scoped key without delete where the provider supports it; bucket lifecycle expiry |

Prices change: confirm them at signup. Hetzner Storage Box (SFTP) works through rclone too. It has no write-only keys or lifecycle rules, though, so it needs `REMOTE_PRUNE=true` and offers weaker protection if the server is compromised.

**B2 lifecycle rule** for 30-day retention: hide files 29 days after upload, then delete hidden files 1 day later (`daysFromUploadingToHiding: 29`, `daysFromHidingToDeleting: 1`). That keeps remote copies within the 30 days the privacy notice promises.

## Install (during an approved deployment)

```sh
sudo apt-get install -y rclone          # Ubuntu 24.04 ships v1.60.1, the version rehearsed
sudo install -m 0600 deploy/offsite.env.example /srv/travel/.local/offsite.env      # then edit
sudo install -m 0600 deploy/rclone.conf.example /srv/travel/secrets/rclone.conf     # then fill in
sudo chmod 0755 deploy/backup.sh
sudo cp deploy/systemd/travel-backup.* deploy/systemd/travel-offsite.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start travel-backup.service       # also starts travel-offsite.service
journalctl -u travel-backup -u travel-offsite -n 20
sudo systemctl enable --now travel-backup.timer travel-offsite.timer
```

Then do one restore drill (below) and set `OFFSITE_REQUIRED=true` and `BACKUP_REQUIRED=true` in `monitor.env`.

- `OnSuccess=` needs systemd 249 or newer; Ubuntu 22.04 and 24.04 have it.
- **Never run rclone with `-v`/`-vv` in a shared log.** Its debug output prints the secret key. `offsite.py` always passes `--quiet` and prints only its own JSON, with rclone's exit code on failure.
- **Escrow the backup key off the server**, in a password manager or printed and stored safely. If the server and the key are lost together, the offsite copies cannot be decrypted.

## Restore drill (monthly, and after schema or key changes)

```sh
offsite() {  # same environment file as the service
  sudo systemd-run --quiet --wait --pipe -p UMask=0077 \
    -p EnvironmentFile=/srv/travel/.local/offsite.env \
    /usr/bin/python3 -I /srv/travel/deploy/offsite.py "$@"
}
offsite status          # newest offsite archive and its age
offsite fetch travel-YYYYMMDDTHHMMSSZ.ctpb /srv/travel/backups/drill-YYYYMMDD
```

- `fetch` downloads into a **new empty** directory and checks the copy:
  - the remote hash;
  - the SHA-256 recorded at upload, which catches remote tampering;
  - the archive header.
- The drill directory and file get the backup directory's owner, so the operations container (UID 10001) can read them.
- Restore into a **new empty database**, never the running one: `ops initialize`, then `ops restore --archive /backups/drill-YYYYMMDD/<name>`, as in the runbook. Then compare table counts.
- Delete the drill directory afterwards. It holds a full copy of user data.

**Erasure after a restore.** A restore brings back records that users deleted after the backup was taken. Their browsers no longer have the session cookie, so nobody can reach those records. They are erased by the purge job once the restored sessions reach their 30-day expiry. That matches the privacy notice's 30-day backup statement. Do not restore a backup older than 30 days.

## Verification on 3 November 2026

| Check | Result |
| --- | --- |
| Unit tests with a fake rclone (`deploy/tests/test_offsite.py`, host Python 3.12) | 6 passed, plus the monitor's new offsite-age test. Covered: upload once; hash mismatch; missing hash; changed local archive; `.part` and other files ignored; invalid remote or flag injection refused; no paths, remotes or rclone stderr in output; retention keeps recent, unverified and newest archives; remote deletion only when enabled; fetch verifies and refuses non-empty directories and tampered copies; ownership hand-off |
| Real rclone v1.60.1 on Ubuntu 24.04 (the VPS distribution, in a container) | All 15 deploy tests passed, including the real-rclone round trip (local backend: copy, stat with hashes, list, fetch, delete) |
| S3 drill against `rclone serve s3` (rclone 1.68.2, local, no provider) | Push of a 1 MB and a 21 MB multipart archive with hash verification; second push copies nothing; byte-identical fetch; tampering on the server caught (`differs_from_uploaded`); wrong secret key fails with no key or endpoint in output |
| **Full restore drill** on the Batch 5 rehearsal stack (restricted roles, current operations image) | Backup under the read-only backup role (8.6 MB) → push → fetch with hash verified → restore into a **fresh empty database** in 3 s → **all 37 table counts and row fingerprints match**; every database check OK afterwards |
| `ops check` (backup role) and `ops purge` (migration role) under restricted roles | Both worked. This closes that open item from Batch 6 preparation: the check flagged 5 ended sessions still holding content, and purge erased them |
| Ruff, strict mypy (`deploy/offsite.py`, `deploy/monitor.py`), Vitest legal tests, secret scan | Passed |

The first restore attempt failed with `PermissionError`: the root-run fetch left the drill directory owned by root with mode 0700. `fetch` now assigns the backup directory's owner, and the rerun passed.

## Not verified

- No real storage provider, B2 key permissions, lifecycle rule or internet upload. `rclone serve s3` and the local backend stand in for them.
- The systemd units, including `OnSuccess=`, the sandboxing options and the hourly retry, have not run on a real host.
- Restore time is for this 8.6 MB database on a laptop. It is not a full disaster-recovery time, which also includes a new machine, images, the model volume, secrets and DNS.
- The Hetzner Storage Box/SFTP path is untested.
