"""Explicitly local Batch 5 rehearsal; never provisions, commits, pushes or launches cloud."""

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".local" / "batch5-rehearsal"
sys.path.insert(0, str(ROOT / "backend"))


def invoke(args, *, binary=False, data=None):
    result = subprocess.run(
        args, check=False, cwd=ROOT, input=data, capture_output=True, text=not binary
    )
    with (WORK / "commands.log").open("ab") as log:
        log.write(("COMMAND " + " ".join(args) + "\n").encode())
        for value in (result.stdout, result.stderr):
            log.write(value if isinstance(value, bytes) else value.encode())
    if result.returncode:
        raise RuntimeError(
            "Local rehearsal command failed; inspect ignored commands.log"
        )
    return result.stdout


def compose(*args):
    state = json.loads((WORK / "state.json").read_text(encoding="utf-8"))
    if not state["project"].startswith("travel-batch5-"):
        raise ValueError("Unexpected rehearsal project")
    return [
        "docker",
        "compose",
        "--env-file",
        str(WORK / "rehearsal.env"),
        "-p",
        state["project"],
        "-f",
        str(ROOT / "deploy/compose.production.yaml"),
        "-f",
        str(ROOT / "deploy/compose.rehearsal.yaml"),
        *args,
    ]


def private_file(name, value):
    path = WORK / "secrets" / name
    with path.open("x", encoding="utf-8") as file:
        file.write(value + "\n")
    os.chmod(path, 0o600)


def prepare():
    if (WORK / "state.json").exists():
        raise ValueError("Existing rehearsal state is preserved; use its next stage")
    (WORK / "secrets").mkdir(parents=True, mode=0o700, exist_ok=True)
    (WORK / "backups").mkdir(mode=0o700, exist_ok=True)
    project = "travel-batch5-" + datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    state = {"project": project, "created_utc": datetime.now(UTC).isoformat()}
    (WORK / "state.json").write_text(json.dumps(state), encoding="utf-8")
    password = {
        name: secrets.token_urlsafe(40)
        for name in ("admin", "migration", "runtime", "backup")
    }
    private_file("admin_password", password["admin"])
    for name, user in (
        ("admin", "travel_admin"),
        ("migration", "travel_migrate"),
        ("runtime", "travel_runtime"),
        ("backup", "travel_backup"),
    ):
        private_file(
            name + "_url",
            f"postgresql+psycopg://{user}:{password[name]}@db:5432/travel",
        )
    private_file("turnstile_secret", "placeholder-not-configured")
    private_file("session_secret", secrets.token_urlsafe(48))
    key = os.urandom(32)
    private_file("backup_key", base64.b64encode(key).decode())
    container = invoke(["docker", "compose", "ps", "-q", "api"]).strip()
    mounts = json.loads(
        invoke(["docker", "inspect", container, "--format", "{{json .Mounts}} "])
    )
    model = next(m["Name"] for m in mounts if m["Destination"] == "/models")
    env = {
        "API_IMAGE": "cultural-travel-release-api:batch5",
        "OPS_IMAGE": "cultural-travel-release-ops:batch5",
        "WEB_IMAGE": "cultural-travel-release-web:batch5",
        "PUBLIC_HOST": "localhost",
        "PUBLIC_ORIGIN": "https://localhost:18443",
        "PROXY_SUBNET": "172.28.250.0/24",
        "MODEL_VOLUME": model,
        "SECRETS_DIR": (WORK / "secrets").as_posix(),
        "BACKUP_DIR": (WORK / "backups").as_posix(),
        "BIND_ADDRESS": "127.0.0.1",
        "HTTP_PORT": "18080",
        "HTTPS_PORT": "18443",
    }
    (WORK / "rehearsal.env").write_text(
        "\n".join(k + "=" + v for k, v in env.items()) + "\n", encoding="utf-8"
    )
    # The only operation against the existing app DB is this consistent read-only dump.
    from app.release_crypto import encrypt

    process = subprocess.Popen(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "db",
            "pg_dump",
            "-U",
            "travel",
            "-d",
            "travel",
            "--format=custom",
            "--no-owner",
            "--no-acl",
            "--schema=public",
            "--schema=graph_checkpoints",
        ],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        with (WORK / "backups" / "source.ctpb").open("xb") as file:
            encrypt(process.stdout, file, key)
        if process.wait(timeout=30):
            raise RuntimeError("Source backup failed")
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
    return {
        "prepared": True,
        "source_database_modified": False,
        "encrypted_source_backup": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=["prepare", "initialize", "restore", "start", "stop", "status"]
    )
    args = parser.parse_args()
    if args.stage == "prepare":
        result = prepare()
    elif args.stage == "initialize":
        invoke(compose("up", "-d", "--wait", "db"))
        result = json.loads(
            invoke(
                compose("--profile", "operations", "run", "--rm", "ops", "initialize")
            )
        )
    elif args.stage == "restore":
        result = json.loads(
            invoke(
                compose(
                    "--profile",
                    "operations",
                    "run",
                    "--rm",
                    "ops",
                    "restore",
                    "--archive",
                    "/backups/source.ctpb",
                )
            )
        )
    elif args.stage == "start":
        invoke(compose("up", "-d", "--wait", "api", "caddy"))
        result = {
            "started": True,
            "url": "https://localhost:18443",
            "public_deployment": False,
        }
    elif args.stage == "stop":
        invoke(compose("stop"))
        result = {
            "stopped_local_rehearsal": True,
            "existing_development_app_untouched": True,
        }
    else:
        result = {
            "project": json.loads((WORK / "state.json").read_text())["project"],
            "services": invoke(compose("ps", "--format", "json")),
        }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
