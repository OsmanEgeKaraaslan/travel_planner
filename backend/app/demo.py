"""Versioned static backend scenarios. Loading them never executes a graph or provider."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agent_tools import Tools

DEMO_PATH = Path(__file__).parents[1] / "data" / "demo" / "scenarios.json"


class DemoGuard:
    run_id = uuid.UUID(int=0)
    external_count = 0
    live = False

    def check(self) -> None:
        pass


def generate(tools: Tools) -> dict[str, Any]:
    guard = DemoGuard()
    destinations = tools.invoke("search_destinations", {"query": "Rome", "limit": 2}, guard)
    military = tools.invoke("search_places", {"query": "military history", "limit": 2}, guard)
    ids = [row["id"] for row in (military.data or {}).get("results", [])[:1]]
    tickets = (
        tools.invoke(
            "check_ticket_options",
            {"place_ids": ids, "visit_date": datetime.now(UTC).date().isoformat(), "adults": 1},
            guard,
        )
        if ids
        else None
    )
    scenarios = [
        {
            "slug": "destination-discovery",
            "title": "Destination discovery",
            "result": destinations.model_dump(mode="json"),
        },
        {
            "slug": "london-interests",
            "title": "London cultural interests",
            "result": military.model_dump(mode="json"),
        },
    ]
    if tickets:
        scenarios.append(
            {
                "slug": "ticket-uncertainty",
                "title": "Official links with unknown inventory",
                "result": tickets.model_dump(mode="json"),
            }
        )
    from app.planning_demo import scenarios as planning_scenarios

    scenarios.extend(planning_scenarios(tools.search))
    return {
        "version": "phase6-demo-v2",
        "mode": "demo",
        "generated_at": datetime.now(UTC).isoformat(),
        "live_execution": False,
        "warnings": ["Saved cultural examples, not current visiting advice."],
        "scenarios": scenarios,
    }


def load(path: Path = DEMO_PATH) -> dict[str, Any] | None:
    try:
        content = path.read_bytes()
        if len(content) > 200000:
            return None
        data = json.loads(content)
        if data.get("mode") != "demo" or data.get("live_execution") is not False:
            return None
        return data if isinstance(data.get("scenarios"), list) else None
    except (OSError, ValueError):
        return None
