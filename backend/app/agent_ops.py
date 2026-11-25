"""Local operator maintenance only. No public endpoint changes live enablement."""

import argparse
import json
from pathlib import Path

from sqlalchemy import select

from app.agent import AgentService
from app.agent_maintenance import prune
from app.config import Settings
from app.db import create_database
from app.demo import generate
from app.models import RuntimeControl
from app.search import QueryEncoder, SearchService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=["status", "enable-live", "disable-live", "prune", "generate-demo"]
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    settings = Settings()
    engine, sessions = create_database(settings.database_url)
    service = AgentService(
        settings, SearchService(sessions, QueryEncoder(args.model_dir) if args.model_dir else None)
    )
    try:
        if args.command in {"enable-live", "disable-live"}:
            enabled = args.command == "enable-live"
            if enabled and (not service.providers.enabled() or not service.turnstile.ready):
                raise ValueError(
                    "A reviewed provider and Turnstile are required; live remains disabled"
                )
            with service.sessions.begin() as db:
                control = db.scalar(
                    select(RuntimeControl)
                    .where(RuntimeControl.name == "live_enabled")
                    .with_for_update()
                )
                if control is None:
                    control = RuntimeControl(
                        name="live_enabled", description="Operator live-call kill switch"
                    )
                    db.add(control)
                control.enabled = enabled
            print(json.dumps({"live_enabled": enabled}))
        elif args.command == "prune":
            print(json.dumps(prune(service.sessions, settings.database_url)))
        elif args.command == "generate-demo":
            if not args.output:
                parser.error("--output is required")
            payload = generate(service.tools)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(json.dumps({"scenarios": len(payload["scenarios"]), "live_execution": False}))
        else:
            with service.sessions() as db:
                control = db.get(RuntimeControl, "live_enabled")
            print(
                json.dumps(
                    {
                        "live_switch": bool(control and control.enabled),
                        "allow_live": settings.allow_live,
                        "llm_provider": settings.llm_provider,
                        "configured_providers": list(service.providers.enabled()),
                        "turnstile_ready": service.turnstile.ready,
                        "turnstile_bypassed": service.turnstile.bypassed,
                        "tools": service.tools.capabilities(),
                    },
                    indent=2,
                )
            )
    finally:
        service.close()
        engine.dispose()


if __name__ == "__main__":
    main()
