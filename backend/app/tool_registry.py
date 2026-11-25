"""One input-contract registry for dispatch and model-visible JSON schemas."""

import json
from collections import Counter
from typing import Any

from pydantic import BaseModel

from app.agent_contracts import PlaceIds, Restaurants, Routes, Tickets, Visiting, WebSearch
from app.planning_contracts import LoadRequest, PlanCommand, SaveRequest
from app.search_contracts import DestinationSearch, PlaceSearch

SCHEMAS: dict[str, type[BaseModel]] = {
    "search_destinations": DestinationSearch,
    "search_places": PlaceSearch,
    "get_place_details": PlaceIds,
    "web_search": WebSearch,
    "check_visiting_info": Visiting,
    "check_ticket_options": Tickets,
    "search_restaurants": Restaurants,
    "calculate_routes": Routes,
    "generate_or_optimize_itinerary": PlanCommand,
    "load_itinerary": LoadRequest,
    "save_itinerary": SaveRequest,
}
TOOL_PROVIDERS = {
    "web_search": "brave",  # Resolved from WEB_SEARCH_PROVIDER at runtime.
    "check_visiting_info": "geoapify",
    "search_restaurants": "geoapify",
    "calculate_routes": "ors",
}


def compact(value: Any) -> Any:
    """Remove annotations, never validation constraints or property names."""
    if isinstance(value, list):
        return [compact(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (
                {name: compact(item) for name, item in child.items()}
                if key in {"properties", "$defs"}
                else compact(child)
            )
            for key, child in value.items()
            if key not in {"title", "description", "default"}
        }
    return value


def validate_model_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return SCHEMAS[name].model_validate(arguments).model_dump(mode="json")


def action_schema(names: tuple[str, ...] | None = None) -> dict[str, Any]:
    definitions: dict[str, Any] = {}
    branches = []
    for name, contract in SCHEMAS.items():
        if names is not None and name not in names:
            continue
        schema = compact(contract.model_json_schema())
        nested = schema.pop("$defs", {})
        for key, definition in nested.items():
            if key in definitions and definitions[key] != definition:
                raise ValueError(f"Conflicting tool schema definition: {key}")
            definitions[key] = definition
        definitions[name] = schema
        branches.append(
            {
                "properties": {
                    "tool": {"const": name},
                    "arguments": {"$ref": f"#/$defs/{name}"},
                }
            }
        )
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["tool", "arguments"],
        "properties": {"tool": {}, "arguments": {}},
        "oneOf": branches,
    }
    # Remove definitions unreachable from the available tool interface.
    used: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].removeprefix("#/$defs/")
                if name not in used:
                    used.add(name)
                    visit(definitions[name])
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(schema)
    schema["$defs"] = {k: v for k, v in definitions.items() if k in used}
    return share_definitions(schema)


def share_definitions(schema: dict[str, Any]) -> dict[str, Any]:
    counts: Counter[str] = Counter()

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            if "type" in node or "anyOf" in node:
                key = json.dumps(node, sort_keys=True, separators=(",", ":"))
                if len(key) >= 50:
                    counts[key] += 1
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    collect(schema)
    shared = {key: f"s{i}" for i, (key, count) in enumerate(counts.items()) if count > 1}

    def replace(node: Any, root: bool = False) -> Any:
        if isinstance(node, list):
            return [replace(value) for value in node]
        if not isinstance(node, dict):
            return node
        key = json.dumps(node, sort_keys=True, separators=(",", ":"))
        if not root and key in shared:
            return {"$ref": f"#/$defs/{shared[key]}"}
        return {key: replace(value) for key, value in node.items()}

    result: dict[str, Any] = replace(schema)
    for key, name in shared.items():
        result["$defs"][name] = replace(json.loads(key), root=True)
    names = {name: f"d{i}" for i, name in enumerate(result["$defs"])}

    def rename(node: Any) -> Any:
        if isinstance(node, list):
            return [rename(value) for value in node]
        if not isinstance(node, dict):
            return node
        return {
            key: (
                "#/$defs/" + names[value[8:]]
                if key == "$ref"
                else {names[k]: rename(v) for k, v in value.items()}
                if key == "$defs"
                else rename(value)
            )
            for key, value in node.items()
        }

    return rename(result)  # type: ignore[no-any-return]
