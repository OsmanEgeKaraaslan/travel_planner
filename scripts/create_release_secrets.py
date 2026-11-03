"""Create separate local release credentials; never overwrite existing paths."""

import argparse
import base64
import os
import secrets
from pathlib import Path
from urllib.parse import urlunsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    directory = args.directory.expanduser().resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    values = {}
    for purpose, role in (
        ("admin", "travel_admin"),
        ("migration", "travel_migrate"),
        ("runtime", "travel_runtime"),
        ("backup", "travel_backup"),
    ):
        password = secrets.token_urlsafe(40)
        values[purpose + "_url"] = urlunsplit(
            ("postgresql+psycopg", f"{role}:{password}@db:5432", "/travel", "", "")
        )
        if purpose == "admin":
            values["admin_password"] = password
    values["turnstile_secret"] = "placeholder-not-configured"
    values["session_secret"] = secrets.token_urlsafe(48)
    values["backup_key"] = base64.b64encode(os.urandom(32)).decode()
    for name, value in values.items():
        path = directory / name
        with path.open("x", encoding="utf-8") as file:
            file.write(value + "\n")
        os.chmod(path, 0o600)
    print(
        "Created eight private secret files (Turnstile remains a placeholder). Restrict directory access and set Linux ownership to UID/GID 10001 before use."
    )


if __name__ == "__main__":
    main()
