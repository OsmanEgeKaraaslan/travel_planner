"""Deterministic intent matching and no-progress keys outside the language model."""

import json
from typing import Any

from app.agent_contracts import MutationIntent, ToolChoice
from app.budgets import fingerprint
from app.tool_registry import SCHEMAS


def authorized(request: dict[str, Any], choice: ToolChoice) -> bool:
    if request.get("task") == choice.tool:
        original = SCHEMAS[choice.tool].model_validate(request.get("arguments", {}))
        return original.model_dump(mode="json") == choice.arguments
    if request.get("task") == "auto":
        for raw in request.get("mutation_intents", []):
            intent = MutationIntent.model_validate(raw)
            if intent.tool == choice.tool and intent.arguments == choice.arguments:
                return True
    return False


def action_key(choice: ToolChoice) -> str:
    # Cosmetic reasons, transport keys and case/whitespace changes are not progress.
    arguments = json.loads(json.dumps(choice.arguments))
    if "query" in arguments:
        arguments["query"] = " ".join(arguments["query"].casefold().split())
    for key in ("exclude_ids", "categories", "exclude_categories", "tag_ids", "country_codes"):
        if key in arguments:
            arguments[key] = sorted(set(arguments[key]))
    if choice.tool == "save_itinerary":
        arguments.pop("idempotency_key", None)
    if choice.tool == "generate_or_optimize_itinerary" and arguments.get("edit"):
        arguments["edit"].pop("reason", None)
    return fingerprint({"tool": choice.tool, "arguments": arguments})
