"""Export the public schema without credentials, database connections or startup jobs."""

import argparse
import json
from pathlib import Path

from app.config import Settings
from app.main import create_app


def public_schema() -> dict[str, object]:
    settings = Settings(
        database_url="postgresql+psycopg://schema:synthetic@localhost/schema_export",
        session_secret="synthetic-schema-export-secret-only-" * 2,
        allow_live=False,
        telemetry_enabled=False,
        _env_file=None,
    )
    return create_app(settings).openapi()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(public_schema(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
