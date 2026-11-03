#!/usr/bin/env python3
"""Offsite copies of the encrypted backups. Standard library plus the rclone binary.

push    upload each local archive not yet copied, then compare size and hash remotely
prune   delete local archives older than RETENTION_DAYS once they are verified offsite
        (remote ones too, only with REMOTE_PRUNE=true); never the newest verified one
fetch   download one archive into a new empty directory for a restore drill
status  print the recorded state

Archives are AES-256-GCM encrypted before they leave the server; this script never
reads the backup key. rclone takes its credentials from RCLONE_CONFIG, so none appear
in argv or output. Install only after deployment approval; see docs/BACKUPS.md.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

NAME = re.compile(r"travel-(\d{8}T\d{6}Z)\.ctpb")
REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*:[A-Za-z0-9._/-]*")
MAGIC = b"CTPBACKUP1\n"
OVERHEAD = len(MAGIC) + 12 + 16  # header, nonce and GCM tag of an empty archive
DAY = 86400
COMMON = [
    "--retries", "3", "--low-level-retries", "10", "--contimeout", "30s",
    "--timeout", "5m", "--stats", "0", "--quiet",
]  # fmt: skip
Runner = Callable[[list[str], float], subprocess.CompletedProcess[bytes]]


class OffsiteError(Exception):
    """A failure whose reason is safe to print and alert on."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def created(name: str) -> float | None:
    match = NAME.fullmatch(name)
    if not match:
        return None
    stamp = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return stamp.timestamp()


def archives(directory: Path) -> list[Path]:
    """Published local archives, oldest first; `.part` files and others are ignored."""
    found = []
    for path in directory.iterdir():
        if created(path.name) is None or path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as file:
            header = file.read(len(MAGIC))
        if header != MAGIC or path.stat().st_size < OVERHEAD:
            raise OffsiteError("invalid_local_archive")
        found.append(path)
    return sorted(found, key=lambda p: p.name)


def digests(path: Path) -> dict[str, str]:
    sums = {
        "md5": hashlib.md5(usedforsecurity=False),
        "sha1": hashlib.sha1(usedforsecurity=False),
        "sha256": hashlib.sha256(),
    }
    with path.open("rb") as file:
        while block := file.read(1 << 20):
            for value in sums.values():
                value.update(block)
    return {name: value.hexdigest() for name, value in sums.items()}


def verify(
    sums: dict[str, str], size: int, entry: dict[str, Any], hashed: bool
) -> bool:
    """Compare a remote listing with local digests; returns whether a hash was compared."""
    if entry.get("Size") != size:
        raise OffsiteError("remote_size_mismatch")
    remote = {k.lower(): str(v).lower() for k, v in (entry.get("Hashes") or {}).items()}
    compared = [name for name in sums if remote.get(name)]
    if any(remote[name] != sums[name] for name in compared):
        raise OffsiteError("remote_hash_mismatch")
    if hashed and not compared:
        raise OffsiteError("remote_hash_unavailable")
    return bool(compared)


def default_runner(env: dict[str, str]) -> Runner:
    def run(args: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            args, capture_output=True, timeout=timeout, env=env, check=False
        )

    return run


class Rclone:
    def __init__(self, env: dict[str, str], runner: Runner) -> None:
        remote = env["OFFSITE_REMOTE"].rstrip("/")
        path = remote.partition(":")[2]
        if not REMOTE.fullmatch(remote) or ".." in path.split("/"):
            raise OffsiteError("invalid_remote")
        self.remote = remote
        self.binary = env.get("RCLONE", "rclone")
        self.runner = runner

    def target(self, name: str) -> str:
        return self.remote + ("" if self.remote.endswith(":") else "/") + name

    def call(self, *args: str, timeout: float = 300) -> bytes:
        try:
            done = self.runner([self.binary, *args, *COMMON], timeout)
        except subprocess.TimeoutExpired:
            raise OffsiteError("rclone_timeout") from None
        except OSError:
            raise OffsiteError("rclone_unavailable") from None
        if done.returncode:
            # rclone exit codes are documented and safe; its stderr may name paths.
            raise OffsiteError(f"rclone_exit_{done.returncode}")
        return done.stdout

    def upload(self, path: Path) -> None:
        # --immutable refuses to replace an existing remote file with other content.
        self.call(
            "copyto", "--immutable", str(path), self.target(path.name), timeout=3600
        )

    def download(self, name: str, path: Path) -> None:
        self.call("copyto", "--immutable", self.target(name), str(path), timeout=3600)

    def stat(self, name: str) -> dict[str, Any]:
        raw = self.call(
            "lsjson", "--stat", "--hash", "--no-mimetype", self.target(name)
        )
        entry = json.loads(raw)
        if not isinstance(entry, dict) or entry.get("IsDir"):
            raise OffsiteError("remote_not_found")
        return entry

    def names(self) -> list[str]:
        raw = self.call(
            "lsjson", "--files-only", "--no-mimetype", "--no-modtime", self.remote
        )
        return sorted(e["Name"] for e in json.loads(raw) if created(str(e.get("Name"))))

    def delete(self, name: str) -> None:
        if created(name) is None:
            raise OffsiteError("refused_remote_delete")
        self.call("deletefile", self.target(name))


def load(path: Path) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"uploaded": {}}
    except ValueError:
        raise OffsiteError("state_unreadable") from None
    state.setdefault("uploaded", {})
    return dict(state)


def save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def push(env: dict[str, str], rclone: Rclone, now: float) -> dict[str, Any]:
    state_path = Path(env["OFFSITE_STATE"])
    state = load(state_path)
    uploaded: dict[str, Any] = state["uploaded"]
    local = archives(Path(env["BACKUP_DIR"]))
    if not local:
        raise OffsiteError("no_local_archive")
    hashed = env.get("REQUIRE_HASH", "true") == "true"
    copied = []
    for path in local:
        info = path.stat()
        record = uploaded.get(path.name)
        if record:
            if (record["size"], record["mtime"]) != (info.st_size, int(info.st_mtime)):
                raise OffsiteError("local_archive_changed")
            continue
        sums = digests(path)
        rclone.upload(path)
        hash_verified = verify(sums, info.st_size, rclone.stat(path.name), hashed)
        uploaded[path.name] = {
            "size": info.st_size,
            "mtime": int(info.st_mtime),
            "sha256": sums["sha256"],
            "hash_verified": hash_verified,
            "verified_at": int(now),
        }
        state["newest_offsite"] = max(path.name, state.get("newest_offsite", ""))
        save(state_path, state)  # Record each verified copy before the next upload.
        copied.append(path.name)
    state["pushed_at"] = int(now)
    save(state_path, state)
    return {
        "copied": len(copied),
        "local_archives": len(local),
        "newest_offsite": state.get("newest_offsite"),
    }


def prune(env: dict[str, str], rclone: Rclone, now: float) -> dict[str, Any]:
    state_path = Path(env["OFFSITE_STATE"])
    state = load(state_path)
    uploaded: dict[str, Any] = state["uploaded"]
    newest = state.get("newest_offsite")
    retention = float(env.get("RETENTION_DAYS", "30")) * DAY
    local = archives(Path(env["BACKUP_DIR"]))
    removed = 0
    for path in local:
        old = now - (created(path.name) or now) > retention
        # Unverified archives stay; the monitor alerts on the missing offsite copy.
        if old and path.name in uploaded and path.name != newest:
            path.unlink()
            removed += 1
    present = {path.name for path in archives(Path(env["BACKUP_DIR"]))}
    state["uploaded"] = {k: v for k, v in uploaded.items() if k in present}
    remote_removed = 0
    if env.get("REMOTE_PRUNE", "false") == "true":
        names = rclone.names()
        for name in names[:-1]:  # Always keep the newest remote archive.
            if now - (created(name) or now) > retention:
                rclone.delete(name)
                remote_removed += 1
    save(state_path, state)
    return {"local_removed": removed, "remote_removed": remote_removed}


def fetch(
    env: dict[str, str], rclone: Rclone, name: str, directory: Path
) -> dict[str, Any]:
    if created(name) is None:
        raise OffsiteError("invalid_archive_name")
    if not directory.is_absolute():
        raise OffsiteError("directory_not_absolute")
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise OffsiteError("directory_not_empty")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    entry = rclone.stat(name)
    path = directory / name
    rclone.download(name, path)
    os.chmod(path, 0o600)
    sums = digests(path)
    hashed = env.get("REQUIRE_HASH", "true") == "true"
    hash_verified = verify(sums, path.stat().st_size, entry, hashed)
    record = load(Path(env["OFFSITE_STATE"]))["uploaded"].get(name)
    if record and record["sha256"] != sums["sha256"]:
        raise OffsiteError("differs_from_uploaded")
    with path.open("rb") as file:
        if file.read(len(MAGIC)) != MAGIC:
            raise OffsiteError("not_an_archive")
    # The operations container (UID 10001) restores from inside BACKUP_DIR: give the
    # drill directory the backup directory's owner instead of root's.
    backups = Path(env["BACKUP_DIR"])
    if directory.parent == backups and hasattr(os, "chown"):
        owner = backups.stat()
        for item in (directory, path):
            os.chown(item, owner.st_uid, owner.st_gid)
    return {
        "fetched": name,
        "path": str(path),
        "hash_verified": hash_verified,
        "matches_upload_record": bool(record),
    }


def status(env: dict[str, str], now: float) -> dict[str, Any]:
    state = load(Path(env["OFFSITE_STATE"]))
    newest = state.get("newest_offsite")
    stamp = created(newest) if newest else None
    return {
        "newest_offsite": newest,
        "age_hours": round((now - stamp) / 3600, 1) if stamp else None,
        "recorded_copies": len(state["uploaded"]),
    }


def main(argv: list[str], env: dict[str, str], runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["push", "prune", "fetch", "status"])
    parser.add_argument("name", nargs="?")
    parser.add_argument("directory", nargs="?", type=Path)
    args = parser.parse_args(argv)
    now = time.time()
    try:
        if args.command == "status":
            result = status(env, now)
        else:
            rclone = Rclone(env, runner or default_runner(env))
            if args.command == "push":
                result = push(env, rclone, now)
            elif args.command == "prune":
                result = prune(env, rclone, now)
            else:
                if not args.name or not args.directory:
                    parser.error("fetch needs an archive name and a new directory")
                result = fetch(env, rclone, args.name, args.directory)
    except OffsiteError as exc:
        print(
            json.dumps(
                {
                    "code": "OFFSITE_FAILED",
                    "operation": args.command,
                    "reason": exc.reason,
                }
            )
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - never print paths, remotes or raw errors
        failure = {
            "code": "OFFSITE_FAILED",
            "operation": args.command,
            "error_type": type(exc).__name__,
        }
        print(json.dumps(failure))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], dict(os.environ)))
