"""Local/CI secret and release-input checks. Never prints matched secret values."""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "private_key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "aws_access_key": re.compile(rb"A[K]IA[0-9A-Z]{16}"),
    "github_token": re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}"),
    "credential_url": re.compile(
        rb"(?:postgresql(?:\+psycopg)?|https?)://[^\s/:]+:([^\s/@]+)@"
    ),
}


def findings(path: str, contents: bytes, known: list[bytes]) -> list[str]:
    problems = []
    normalized = path.replace("\\", "/")
    basename = normalized.rsplit("/", 1)[-1]
    if (basename.startswith(".env") or ".env" in basename) and basename not in {
        ".env.example",
        "production.env.example",
        "monitor.env.example",
        "offsite.env.example",
    }:
        problems.append("private_environment_file")
    if any(
        part in normalized.split("/")
        for part in (".local", "secrets", "credentials", "backups")
    ):
        problems.append("private_operational_path")
    if any(value and value in contents for value in known):
        problems.append("known_local_private_value")
    for name, pattern in PATTERNS.items():
        for match in pattern.finditer(contents):
            if name == "credential_url" and match.group(1) == b"{password[name]}":
                continue  # Runtime f-string expression; no credential literal.
            fixture = normalized.startswith("backend/tests/") or normalized.endswith(
                ".test.ts"
            )
            if (
                name == "credential_url"
                and fixture
                and match.group(1).lower()
                in {b"p", b"pass", b"password", b"secret", b"pw", b"x"}
            ):
                continue  # Deliberate short credentials in URL-rejection fixtures only.
            if name == "credential_url" and any(
                marker in match.group(1).lower()
                for marker in (
                    b"synthetic",
                    b"placeholder",
                    b"replace-with",
                    b"schema",
                    b"test",
                    b"${",
                )
            ):
                continue
            problems.append(name)
    return sorted(set(problems))


LEGAL_PAGES = ("index.html", "privacy.html", "terms.html", "credits.html")
UNCONFIGURED = b"OPERATOR-NOT-CONFIGURED"


def launch_findings(dist: Path) -> list[dict[str, str]]:
    """A public build must ship every legal page with a configured operator."""
    problems = []
    for page in LEGAL_PAGES:
        if not (dist / page).is_file():
            problems.append({"file": f"frontend/dist/{page}", "rule": "missing_page"})
    assets = (
        sorted((dist / "assets").glob("*.js")) if (dist / "assets").is_dir() else []
    )
    for path in assets:
        if UNCONFIGURED in path.read_bytes():
            problems.append(
                {
                    "file": f"frontend/dist/assets/{path.name}",
                    "rule": "operator_not_configured",
                }
            )
    return problems


def main() -> int:
    private = []
    env = ROOT / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name in {
                "DATABASE_PASSWORD",
                "SESSION_SECRET",
                "WIKIMEDIA_USER_AGENT",
                "TURNSTILE_SECRET_KEY",
                "GEMINI_API_KEY",
            }:
                value = value.strip().strip("\"'")
                if value and not value.lower().startswith(
                    ("placeholder", "replace", "your-")
                ):
                    private.append(value.encode())
                    if name == "WIKIMEDIA_USER_AGENT":
                        private.extend(
                            re.findall(
                                rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                                value.encode(),
                            )
                        )
    raw = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    files = sorted({p.decode() for p in raw.split(b"\0") if p})
    errors = []
    for name in files:
        path = ROOT / name
        if path.is_file():
            for rule in findings(name, path.read_bytes(), private):
                errors.append({"file": name, "rule": rule})
    if "--launch" in sys.argv[1:]:
        errors.extend(launch_findings(ROOT / "frontend" / "dist"))
    result = {"files_checked": len(files), "passed": not errors, "findings": errors}
    print(json.dumps(result, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
