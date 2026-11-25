"""Batch 1 boundaries: real contracts, synthetic providers, no external calls."""

import json
import uuid
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from app.agent_contracts import (
    Envelope,
    FinishChoice,
    Point,
    Routes,
    ToolChoice,
    ToolReceipt,
    TurnInput,
)
from app.agent_model import MistralActions
from app.agent_tools import Tools
from app.planning_contracts import EditRequest, LoadRequest, SaveRequest, TripConstraints
from app.provider_http import ProviderFault
from app.search_contracts import Bounds, PlaceSearch, Radius
from app.tool_registry import SCHEMAS, TOOL_PROVIDERS, action_schema, compact

ID = str(uuid.UUID(int=1))


@pytest.mark.parametrize("value", [True, False, "1", 1.0, -1, 12])
def test_finish_rejects_coerced_or_out_of_range_indices(value):
    with pytest.raises(ValidationError):
        FinishChoice.model_validate_json(json.dumps({"result_indices": [value]}))


@pytest.mark.parametrize("value", ["true", "false", 0, 1, None])
@pytest.mark.parametrize("field", ["accept_provisional", "allow_estimated_walking"])
def test_turn_consent_requires_literal_boolean(field, value):
    with pytest.raises(ValidationError):
        TurnInput.model_validate_json(json.dumps({"message": "test", field: value}))


@pytest.mark.parametrize("value", ["true", "false", 0, 1])
def test_nested_and_direct_planning_consent_cannot_be_coerced(value):
    payloads = [
        (
            TripConstraints,
            {"destination_id": ID, "date_from": "2027-05-03", "allow_estimated_walking": value},
        ),
        (
            TripConstraints,
            {"destination_id": ID, "date_from": "2027-05-03", "require_checked_hours": value},
        ),
        (
            SaveRequest,
            {"proposal_id": ID, "idempotency_key": "synthetic-save", "accept_provisional": value},
        ),
        (
            EditRequest,
            {
                "base_revision": 1,
                "action": "remove",
                "day_id": ID,
                "item_id": ID,
                "accept_provisional": value,
            },
        ),
    ]
    for contract, payload in payloads:
        with pytest.raises(ValidationError):
            contract.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize("value", [True, False, "1", 1.0])
def test_counts_references_and_money_are_strict_integers(value):
    payloads = [
        (PlaceSearch, {"query": "history", "limit": value}),
        (LoadRequest, {"itinerary_id": ID, "revision": value}),
        (TripConstraints, {"destination_id": ID, "date_from": "2027-05-03", "days": value}),
        (TripConstraints, {"destination_id": ID, "date_from": "2027-05-03", "budget_pence": value}),
        (EditRequest, {"base_revision": value, "action": "remove", "day_id": ID, "item_id": ID}),
    ]
    for contract, payload in payloads:
        with pytest.raises(ValidationError):
            contract.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize("value", [True, False, "51.5", float("nan"), float("inf")])
def test_every_public_coordinate_contract_rejects_bad_numeric_types(value):
    for contract, payload in [
        (Point, {"latitude": value, "longitude": 0}),
        (Radius, {"latitude": 0, "longitude": value, "km": 1}),
        (Radius, {"latitude": 0, "longitude": 0, "km": value}),
        (Bounds, {"west": value, "east": 1, "south": 0, "north": 1}),
        (
            Routes,
            {"points": [{"latitude": value, "longitude": 0}, {"latitude": 0, "longitude": 0}]},
        ),
    ]:
        with pytest.raises(ValidationError):
            contract.model_validate(payload)


def test_normal_json_dates_uuids_integer_coordinates_and_defaults_survive():
    choice = ToolChoice.model_validate_json(
        json.dumps(
            {
                "tool": "generate_or_optimize_itinerary",
                "arguments": {
                    "create": {
                        "constraints": {
                            "destination_id": ID,
                            "date_from": "2027-05-03",
                            "days": 2,
                            "start": {"latitude": 51, "longitude": 0},
                            "allow_estimated_walking": True,
                        }
                    }
                },
            }
        )
    )
    constraints = choice.arguments["create"]["constraints"]
    assert constraints["date_from"] == "2027-05-03"
    assert constraints["destination_id"] == ID
    assert constraints["start"]["latitude"] == 51.0
    assert constraints["require_checked_hours"] is False
    assert FinishChoice.model_validate_json('{"result_indices":[0,11]}').result_indices == [0, 11]


def test_model_action_validates_nested_arguments_before_dispatch():
    with pytest.raises(ValidationError):
        ToolChoice.model_validate_json(
            json.dumps(
                {
                    "tool": "save_itinerary",
                    "arguments": {
                        "proposal_id": ID,
                        "idempotency_key": "synthetic-save",
                        "accept_provisional": "true",
                    },
                }
            )
        )


def expand(node, definitions):
    if isinstance(node, list):
        return [expand(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return expand(definitions[node["$ref"][8:]], definitions)
    return {key: expand(value, definitions) for key, value in node.items() if key != "$defs"}


def test_model_schemas_preserve_every_contract_constraint_and_reference():
    schema = action_schema()
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["tool", "arguments"]
    assert {b["properties"]["tool"]["const"] for b in schema["oneOf"]} == set(SCHEMAS)
    for branch in schema["oneOf"]:
        name = branch["properties"]["tool"]["const"]
        original = compact(SCHEMAS[name].model_json_schema())
        assert expand(branch["properties"]["arguments"], schema["$defs"]) == expand(
            original, original.get("$defs", {})
        )


def test_compaction_does_not_remove_properties_named_like_schema_annotations():
    assert compact(
        {
            "properties": {
                "title": {"type": "string", "title": "Title"},
                "default": {"type": "boolean"},
            }
        }
    ) == {"properties": {"title": {"type": "string"}, "default": {"type": "boolean"}}}


class FakeHTTP:
    # Synthetic ceiling sized for the current instruction + schema bytes; not a quote.
    def __init__(self, maximum=3500, reply=None):
        self.calls = []
        self.reply = reply or {
            "name": "select_tool",
            "arguments": json.dumps(
                {
                    "tool": "search_places",
                    "arguments": {"query": "history"},
                }
            ),
        }
        self.settings = SimpleNamespace(
            available=lambda provider: provider == "mistral",
            tool_available=lambda tool: tool not in TOOL_PROVIDERS,
            policies={
                "mistral": SimpleNamespace(
                    input_micro_per_million=150000,
                    output_micro_per_million=600000,
                    maximum_cost_micro=maximum,
                )
            },
        )

    def call(self, guard, provider, endpoint, **kwargs):
        self.calls.append(kwargs["body"])
        return {"choices": [{"message": {"tool_calls": [{"function": self.reply}]}}]}


def test_generated_schemas_fit_simple_action_and_reserved_money():
    http = FakeHTTP()
    action, used_input, used_output = MistralActions(http).choose(
        None,
        [{"role": "user", "content": "Find history"}],
        [],
        24000,
        6000,
    )
    assert isinstance(action, ToolChoice) and action.tool == "search_places"
    assert 8000 < used_input <= 16000 and used_output == 1500
    body = http.calls[0]
    branches = body["tools"][0]["function"]["parameters"]["oneOf"]
    assert "web_search" not in {b["properties"]["tool"]["const"] for b in branches}
    assert body["tools"][1]["function"]["parameters"] == compact(FinishChoice.model_json_schema())


@pytest.mark.parametrize(
    "remaining, maximum, code",
    [
        (1000, 3000, "TOKEN_LIMIT"),
        (24000, 1, "BUDGET_DENIED"),
    ],
)
def test_schema_overhead_never_bypasses_run_or_money_limits(remaining, maximum, code):
    http = FakeHTTP(maximum)
    with pytest.raises(ProviderFault, match=code):
        MistralActions(http).choose(None, [], [], remaining, 6000)
    assert not http.calls


def test_coerced_model_action_is_rejected_instead_of_becoming_consent():
    http = FakeHTTP(
        reply={
            "name": "select_tool",
            "arguments": json.dumps(
                {
                    "tool": "save_itinerary",
                    "arguments": {
                        "proposal_id": ID,
                        "idempotency_key": "synthetic-save",
                        "accept_provisional": "true",
                    },
                }
            ),
        }
    )
    with pytest.raises(ProviderFault, match="INVALID_MODEL_ACTION"):
        MistralActions(http).choose(None, [], [], 24000, 6000)


@pytest.mark.parametrize(
    "tool, data",
    [
        ("search_places", None),
        (
            "search_places",
            {
                "kind": "destination",
                "mode": "hybrid",
                "profile": None,
                "results": [],
                "warnings": [],
                "evidence_tokens": 0,
            },
        ),
        ("get_place_details", {"places": [{"id": ID, "name": "missing coordinates"}]}),
        ("calculate_routes", {"legs": [], "profile": "teleport", "points": []}),
        ("web_search", {"results": [{"url": "https://example.invalid", "snippet": "unsafe"}]}),
    ],
)
def test_bad_typed_tool_outputs_fail_before_persistence(monkeypatch, tool, data):
    monkeypatch.setattr(Tools, "_invoke", lambda *args: Envelope(status="ok", data=data))
    tools = Tools(None, None)
    result = tools.invoke(tool, {}, None)
    assert result.code == "INVALID_TOOL_RESULT" and result.data is None


def test_route_receipt_roundtrip_keeps_wire_aliases_and_zero_unknown_distinction():
    receipt = TypeAdapter(ToolReceipt).validate_python(
        {
            "tool": "calculate_routes",
            "status": "ok",
            "data": {
                "points": [{"latitude": 0, "longitude": 0}, {"latitude": 1, "longitude": 1}],
                "profile": "walk",
                "legs": [
                    {
                        "from": 0,
                        "to": 1,
                        "duration_s": {
                            "value": 0,
                            "evidence": "provider_reported",
                            "citations": [{"provider": "ors"}],
                        },
                        "distance_m": {"value": None, "evidence": "unknown"},
                    }
                ],
            },
        }
    )
    payload = receipt.model_dump(mode="json")
    assert payload["data"]["legs"][0]["from"] == 0
    assert payload["data"]["legs"][0]["duration_s"]["value"] == 0
    assert payload["data"]["legs"][0]["distance_m"]["value"] is None
    payload["data"]["legs"][0]["duration_s"]["value"] = True
    with pytest.raises(ValidationError):
        TypeAdapter(ToolReceipt).validate_python(payload)
    payload["data"]["legs"][0]["duration_s"]["value"] = 0
    payload["data"]["legs"][0]["to"] = 2
    with pytest.raises(ValidationError):
        TypeAdapter(ToolReceipt).validate_python(payload)


@pytest.mark.integration
def test_http_rejects_coerced_consent_and_coordinates_before_any_run(config, catalogue, db):
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from app.agent_models import AgentRun
    from app.main import create_app

    app = create_app(config)
    app.state.search = catalogue
    with TestClient(app, base_url="https://travel.test") as client:
        owner = client.post("/api/v1/sessions", headers={"origin": "https://travel.test"}).json()
        headers = {"origin": "https://travel.test", "x-csrf-token": owner["csrf_token"]}
        conversation = client.post("/api/v1/conversations", headers=headers, json={}).json()["id"]
        requests = [
            (
                f"/api/v1/conversations/{conversation}/messages",
                {"message": "test", "accept_provisional": "true"},
            ),
            (
                "/api/v1/itineraries",
                {
                    "proposal_id": ID,
                    "idempotency_key": "synthetic-save",
                    "accept_provisional": "true",
                },
            ),
            (
                "/api/v1/itinerary-proposals",
                {"constraints": {"destination_id": ID, "date_from": "2027-05-03", "days": True}},
            ),
            (
                "/api/v1/search/places",
                {"query": "history", "radius": {"latitude": True, "longitude": 0, "km": 1}},
            ),
        ]
        for path, payload in requests:
            response = client.post(
                path, headers={**headers, "Idempotency-Key": "synthetic-key"}, json=payload
            )
            assert response.status_code == 422
        with db() as session:
            assert session.scalar(select(func.count()).select_from(AgentRun)) == 0


@pytest.mark.integration
def test_invalid_tool_output_is_not_persisted_as_success(service, db, monkeypatch):
    from agent_fixtures import admit
    from sqlalchemy import select

    from app.agent_models import AgentRun, ToolExecution

    monkeypatch.setattr(
        Tools,
        "_invoke",
        lambda *args: Envelope(
            status="ok",
            data={"results": [{"unsupported_claim": "invented"}]},
        ),
    )
    run_id, _, _ = admit(service, db)
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        receipt = session.scalar(select(ToolExecution).where(ToolExecution.run_id == run_id))
        assert run.status == "partial"
        assert receipt.result["code"] == "INVALID_TOOL_RESULT"
        assert receipt.result["data"] is None
        assert "invented" not in json.dumps(run.result)
