"""Offsite copy logic against a fake rclone; a real-rclone test runs when RCLONE_BIN is set."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "offsite.py"
spec = importlib.util.spec_from_file_location("travel_offsite", SOURCE)
assert spec and spec.loader
offsite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(offsite)

DAY = 86400
JAN = offsite.created("travel-20270101T000000Z.ctpb")


def archive(directory: Path, stamp: str, body: bytes = b"ciphertext") -> Path:
    path = directory / f"travel-{stamp}.ctpb"
    path.write_bytes(offsite.MAGIC + b"n" * 12 + body + b"t" * 16)
    return path


class FakeRclone:
    """Maps `offsite:bucket/travel/<name>` onto a directory; reports MD5 like S3."""

    def __init__(self, root: Path, hashes: bool = True) -> None:
        self.root = root
        self.hashes = hashes
        self.corrupt = False
        self.calls: list[list[str]] = []
        root.mkdir(exist_ok=True)

    def local(self, target: str) -> Path:
        assert target.startswith("offsite:bucket/travel")
        return self.root / target.removeprefix("offsite:bucket/travel").lstrip("/")

    def __call__(self, args, timeout):
        self.calls.append(args)
        assert args[0] == "rclone" and args[-len(offsite.COMMON) :] == offsite.COMMON
        command, *rest = args[1 : -len(offsite.COMMON)]
        out = b""
        if command == "copyto":
            source, target = rest[-2:]
            src = (
                Path(source)
                if not source.startswith("offsite:")
                else self.local(source)
            )
            dst = (
                Path(target)
                if not target.startswith("offsite:")
                else self.local(target)
            )
            if dst.exists() and dst.read_bytes() != src.read_bytes():
                return subprocess.CompletedProcess(args, 4, b"", b"")
            shutil.copyfile(src, dst)
            if self.corrupt and target.startswith("offsite:"):
                dst.write_bytes(dst.read_bytes()[:-1] + b"X")
        elif command == "lsjson" and "--stat" in rest:
            path = self.local(rest[-1])
            if not path.exists():
                return subprocess.CompletedProcess(args, 3, b"", b"")
            entry = {"Name": path.name, "Size": path.stat().st_size, "IsDir": False}
            if self.hashes:
                entry["Hashes"] = {"md5": hashlib.md5(path.read_bytes()).hexdigest()}
            out = json.dumps(entry).encode()
        elif command == "lsjson":
            out = json.dumps([{"Name": p.name} for p in self.root.iterdir()]).encode()
        elif command == "deletefile":
            self.local(rest[-1]).unlink()
        else:
            raise AssertionError(command)
        return subprocess.CompletedProcess(args, 0, out, b"")


@pytest.fixture
def setup(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    env = {
        "BACKUP_DIR": str(backups),
        "OFFSITE_REMOTE": "offsite:bucket/travel/",
        "OFFSITE_STATE": str(tmp_path / "state" / "state.json"),
        "RETENTION_DAYS": "30",
    }
    fake = FakeRclone(tmp_path / "remote")
    return env, backups, fake


def run(env, fake, *argv, capsys):
    code = offsite.main(list(argv), env, runner=fake)
    return code, json.loads(capsys.readouterr().out)


def test_push_uploads_once_verifies_hash_and_ignores_partial_files(setup, capsys):
    env, backups, fake = setup
    archive(backups, "20270101T000000Z")
    archive(backups, "20270102T000000Z", b"second")
    (backups / "travel-20270103T000000Z.ctpb.part").write_bytes(b"incomplete")
    (backups / "notes.txt").write_text("not an archive")

    code, result = run(env, fake, "push", capsys=capsys)
    assert code == 0 and result["copied"] == 2
    assert result["newest_offsite"] == "travel-20270102T000000Z.ctpb"
    assert sorted(p.name for p in fake.root.iterdir()) == [
        "travel-20270101T000000Z.ctpb",
        "travel-20270102T000000Z.ctpb",
    ]
    state = json.loads(Path(env["OFFSITE_STATE"]).read_text())
    assert all(r["hash_verified"] for r in state["uploaded"].values())

    fake.calls.clear()
    code, result = run(env, fake, "push", capsys=capsys)
    assert code == 0 and result["copied"] == 0 and fake.calls == []


def test_push_fails_on_hash_mismatch_missing_hash_or_changed_archive(setup, capsys):
    env, backups, fake = setup
    path = archive(backups, "20270101T000000Z")
    fake.corrupt = True
    code, result = run(env, fake, "push", capsys=capsys)
    assert (code, result["reason"]) == (1, "remote_hash_mismatch")
    assert not Path(env["OFFSITE_STATE"]).exists()  # Nothing recorded as offsite.

    fake.corrupt, fake.hashes = False, False
    shutil.rmtree(fake.root)
    fake.root.mkdir()
    code, result = run(env, fake, "push", capsys=capsys)
    assert result["reason"] == "remote_hash_unavailable"
    env["REQUIRE_HASH"] = "false"
    assert run(env, fake, "push", capsys=capsys)[0] == 0

    path.write_bytes(path.read_bytes() + b"tampered")
    code, result = run(env, fake, "push", capsys=capsys)
    assert result["reason"] == "local_archive_changed"


def test_failures_print_reasons_but_no_paths_or_remote(setup, capsys):
    env, backups, fake = setup
    (backups / "travel-20270101T000000Z.ctpb").write_bytes(b"plaintext dump?")
    code, result = run(env, fake, "push", capsys=capsys)
    assert result == {
        "code": "OFFSITE_FAILED",
        "operation": "push",
        "reason": "invalid_local_archive",
    }

    env["OFFSITE_REMOTE"] = "--config=/etc/shadow"
    assert run(env, fake, "push", capsys=capsys)[1]["reason"] == "invalid_remote"
    env["OFFSITE_REMOTE"] = "offsite:bucket/../other"
    assert run(env, fake, "push", capsys=capsys)[1]["reason"] == "invalid_remote"

    env["OFFSITE_REMOTE"] = "offsite:bucket/travel"
    (backups / "travel-20270101T000000Z.ctpb").unlink()
    archive(backups, "20270101T000000Z")

    def broken(args, timeout):
        return subprocess.CompletedProcess(args, 7, b"", b"secret-bucket denied")

    code = offsite.main(["push"], env, runner=broken)
    output = capsys.readouterr().out
    assert code == 1 and json.loads(output)["reason"] == "rclone_exit_7"
    assert "secret-bucket" not in output and str(backups) not in output


def test_prune_keeps_recent_unverified_and_newest_archives(setup, capsys):
    env, backups, fake = setup
    for stamp in ("20270101T000000Z", "20270102T000000Z", "20270120T000000Z"):
        archive(backups, stamp, stamp.encode())
    assert run(env, fake, "push", capsys=capsys)[0] == 0
    unverified = archive(backups, "20261201T000000Z")  # Old but never copied.

    now = JAN + 35 * DAY  # prune directly: main() uses the real clock.
    rclone = offsite.Rclone(env, fake)
    result = offsite.prune(env, rclone, now)
    assert result == {"local_removed": 2, "remote_removed": 0}
    assert sorted(p.name for p in backups.iterdir()) == [
        unverified.name,
        "travel-20270120T000000Z.ctpb",
    ]
    assert len(list(fake.root.iterdir())) == 3  # Remote untouched by default.

    env["REMOTE_PRUNE"] = "true"
    assert offsite.prune(env, rclone, now)["remote_removed"] == 2
    assert [p.name for p in fake.root.iterdir()] == ["travel-20270120T000000Z.ctpb"]
    # Even far in the future the newest copy stays, locally and remotely.
    assert offsite.prune(env, rclone, now + 400 * DAY) == {
        "local_removed": 0,
        "remote_removed": 0,
    }


def test_fetch_restores_an_identical_copy_into_a_new_directory(
    setup, capsys, tmp_path, monkeypatch
):
    env, backups, fake = setup
    original = archive(backups, "20270101T000000Z", os.urandom(4096))
    assert run(env, fake, "push", capsys=capsys)[0] == 0
    drill = tmp_path / "drill"
    code, result = run(env, fake, "fetch", original.name, str(drill), capsys=capsys)
    assert code == 0 and result["hash_verified"] and result["matches_upload_record"]
    assert (drill / original.name).read_bytes() == original.read_bytes()

    code, result = run(env, fake, "fetch", original.name, str(drill), capsys=capsys)
    assert result["reason"] == "directory_not_empty"
    code, result = run(
        env, fake, "fetch", "../etc/passwd", str(tmp_path / "x"), capsys=capsys
    )
    assert result["reason"] == "invalid_archive_name"

    owned = []
    monkeypatch.setattr(offsite.os, "chown", lambda *a: owned.append(a), raising=False)
    inside = backups / "drill-1"
    assert run(env, fake, "fetch", original.name, str(inside), capsys=capsys)[0] == 0
    uid, gid = backups.stat().st_uid, backups.stat().st_gid
    assert owned == [(inside, uid, gid), (inside / original.name, uid, gid)]

    (fake.root / original.name).write_bytes(original.read_bytes()[:-1] + b"Z")
    code, result = run(
        env, fake, "fetch", original.name, str(tmp_path / "d2"), capsys=capsys
    )
    assert result["reason"] == "differs_from_uploaded"


def test_status_reports_age_without_contacting_remote(setup, capsys):
    env, backups, fake = setup
    archive(backups, "20270101T000000Z")
    run(env, fake, "push", capsys=capsys)
    fake.calls.clear()
    code, result = run(env, fake, "status", capsys=capsys)
    assert code == 0 and result["newest_offsite"] == "travel-20270101T000000Z.ctpb"
    assert result["recorded_copies"] == 1 and fake.calls == []


@pytest.mark.skipif(
    not os.environ.get("RCLONE_BIN"), reason="set RCLONE_BIN to test real rclone"
)
def test_real_rclone_round_trip(tmp_path, capsys):
    """Real rclone with its local backend: copy, stat/hash, list, fetch and delete."""
    backups, remote = tmp_path / "backups", tmp_path / "remote"
    backups.mkdir()
    remote.mkdir()
    env = dict(os.environ) | {
        "RCLONE": os.environ["RCLONE_BIN"],
        "RCLONE_CONFIG": str(tmp_path / "absent.conf"),
        "RCLONE_CONFIG_OFFSITE_TYPE": "local",
        "BACKUP_DIR": str(backups),
        "OFFSITE_REMOTE": f"offsite:{remote}",
        "OFFSITE_STATE": str(tmp_path / "state.json"),
        "REMOTE_PRUNE": "true",
    }
    old = archive(backups, "20270101T000000Z", os.urandom(1 << 20))
    archive(backups, "20270201T000000Z", os.urandom(1 << 20))
    assert offsite.main(["push"], env) == 0
    assert json.loads(capsys.readouterr().out)["copied"] == 2
    assert (remote / old.name).read_bytes() == old.read_bytes()
    assert offsite.main(["fetch", old.name, str(tmp_path / "drill")], env) == 0
    assert json.loads(capsys.readouterr().out)["hash_verified"] is True
    rclone = offsite.Rclone(env, offsite.default_runner(env))
    assert offsite.prune(env, rclone, JAN + 45 * DAY) == {
        "local_removed": 1,
        "remote_removed": 1,
    }
    assert [p.name for p in remote.iterdir()] == ["travel-20270201T000000Z.ctpb"]
