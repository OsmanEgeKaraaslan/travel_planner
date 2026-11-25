"""Gemini responses/prices are synthetic fixtures, not live-provider evidence."""

import copy
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from agent_fixtures import admit, configure_live
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select

from app.agent_contracts import FinishChoice, ToolChoice
from app.agent_models import AgentRun, ProviderMinute
from app.agent_policy import GEMINI_MODEL, MODELS, ProviderPolicy, ProviderSettings
from app.config import Settings
from app.gemini_model import GEMINI_WITHHELD, GeminiActions, declarations, gemini_schema
from app.models import BudgetAccount, Dispatch, RuntimeControl
from app.provider_http import ENDPOINTS, ProviderFault
from app.tool_registry import SCHEMAS, TOOL_PROVIDERS, compact


def reply(name="finish", arguments=None, usage=True):
    payload = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "functionCall": {
                                "name": name,
                                "args": arguments
                                if arguments is not None
                                else {"result_indices": []},
                            }
                        }
                    ],
                },
            }
        ]
    }
    if usage:
        payload["usageMetadata"] = {
            "promptTokenCount": 100,
            "candidatesTokenCount": 10,
            "thoughtsTokenCount": 0,
            "totalTokenCount": 110,
        }
    return payload


class FakeHTTP:
    def __init__(self, payload=None, maximum=25000):
        self.payload = payload if payload is not None else reply()
        self.calls = []
        self.settings = SimpleNamespace(
            available=lambda provider: provider == "gemini",
            tool_available=lambda tool: tool not in TOOL_PROVIDERS,
            policies={
                "gemini": SimpleNamespace(
                    input_micro_per_million=300000,
                    output_micro_per_million=2500000,
                    maximum_cost_micro=maximum,
                )
            },
        )

    def call(self, guard, provider, endpoint, **kwargs):
        assert provider == endpoint == "gemini"
        self.calls.append(kwargs["body"])
        kwargs["model_usage"].http_attempted = True
        self.cost = kwargs["actual_model_cost"](self.payload)
        return self.payload


def choose(http, remaining_input=24000, remaining_output=6000):
    guard = SimpleNamespace(model_usage=[])
    result = GeminiActions(http).choose(
        guard,
        [
            {
                "role": "user",
                "content": "Find history; private@example.invalid https://private.invalid",
            }
        ],
        [],
        remaining_input,
        remaining_output,
    )
    return result, guard


def test_native_body_uses_generated_contracts_and_disables_thinking_and_builtins():
    http = FakeHTTP(reply("search_places", {"query": "history"}))
    (action, input_bound, output_bound), guard = choose(http)
    assert isinstance(action, ToolChoice) and action.tool == "search_places"
    assert 8000 < input_bound <= 32000 and output_bound == 1500
    body = http.calls[0]
    assert body["generationConfig"] == {
        "temperature": 0,
        "candidateCount": 1,
        "maxOutputTokens": 1500,
        "thinkingConfig": {"thinkingBudget": 0, "includeThoughts": False},
    }
    assert set(body["tools"][0]) == {"functionDeclarations"}
    visible = {item["name"]: item for item in body["tools"][0]["functionDeclarations"]}
    assert "web_search" not in visible and "calculate_routes" not in visible
    assert visible["search_places"]["parametersJsonSchema"] == gemini_schema(
        compact(SCHEMAS["search_places"].model_json_schema())
    )
    assert body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    assert "private@example.invalid" not in json.dumps(
        body
    ) and "https://private.invalid" not in json.dumps(body)
    assert guard.model_usage[0].reported_input == 100
    assert isinstance(choose(FakeHTTP())[0][0], FinishChoice)


@pytest.mark.parametrize(
    "change",
    [
        "parallel",
        "text",
        "unknown",
        "unavailable",
        "coercion",
        "extra",
        "truncated",
        "blocked",
        "empty",
        "multiple_candidates",
        "string_args",
        "oversized",
    ],
)
def test_invalid_native_actions_never_become_tools(change):
    payload = reply()
    candidate = payload["candidates"][0]
    part = candidate["content"]["parts"][0]
    if change == "parallel":
        candidate["content"]["parts"].append(copy.deepcopy(part))
    elif change == "text":
        candidate["content"]["parts"] = [{"text": "Invented availability"}]
    elif change == "unknown":
        part["functionCall"]["name"] = "execute_shell"
    elif change == "unavailable":
        part["functionCall"] = {"name": "web_search", "args": {"query": "history"}}
    elif change == "coercion":
        part["functionCall"] = {
            "name": "save_itinerary",
            "args": {
                "proposal_id": "00000000-0000-0000-0000-000000000001",
                "idempotency_key": "synthetic",
                "accept_provisional": "true",
            },
        }
    elif change == "extra":
        part["functionCall"] = {
            "name": "search_places",
            "args": {"query": "history", "url": "https://evil.invalid"},
        }
    elif change == "truncated":
        candidate["finishReason"] = "MAX_TOKENS"
    elif change == "blocked":
        payload["promptFeedback"] = {"blockReason": "SAFETY"}
    elif change == "empty":
        payload["candidates"] = []
    elif change == "multiple_candidates":
        payload["candidates"].append(copy.deepcopy(candidate))
    elif change == "string_args":
        part["functionCall"]["args"] = "{}"
    elif change == "oversized":
        part["functionCall"]["args"] = {"query": "x" * 6001}
    with pytest.raises(ProviderFault, match="INVALID_MODEL_ACTION"):
        choose(FakeHTTP(payload))


@pytest.mark.parametrize(
    "remaining,maximum,code", [(1000, 25000, "TOKEN_LIMIT"), (24000, 1, "BUDGET_DENIED")]
)
def test_input_schema_overhead_and_money_checks_precede_dispatch(remaining, maximum, code):
    http = FakeHTTP(maximum=maximum)
    with pytest.raises(ProviderFault, match=code):
        choose(http, remaining_input=remaining)
    assert not http.calls


def test_usage_prices_thinking_and_tool_input_conservatively_without_cache_discount():
    payload = reply()
    payload["usageMetadata"] = {
        "promptTokenCount": 100,
        "candidatesTokenCount": 10,
        "thoughtsTokenCount": 20,
        "toolUsePromptTokenCount": 5,
        "cachedContentTokenCount": 50,
        "totalTokenCount": 135,
    }
    http = FakeHTTP(payload)
    _, guard = choose(http)
    observation = guard.model_usage[0]
    assert observation.reported_input == 105 and observation.reported_output == 30
    assert http.cost == 128


@pytest.mark.parametrize(
    "usage",
    [
        None,
        {},
        {"promptTokenCount": True, "candidatesTokenCount": 10},
        {"promptTokenCount": 100, "candidatesTokenCount": -1},
    ],
)
def test_missing_or_invalid_usage_charges_unknown_exposure(usage):
    payload = reply()
    payload["usageMetadata"] = usage
    http = FakeHTTP(payload)
    _, guard = choose(http)
    assert http.cost is None and guard.model_usage[0].status != "reported"


@pytest.mark.parametrize(
    "usage",
    [
        {"promptTokenCount": 999999, "candidatesTokenCount": 1},
        {"promptTokenCount": 100, "candidatesTokenCount": 1500, "thoughtsTokenCount": 1},
        {"promptTokenCount": 100, "candidatesTokenCount": 10, "totalTokenCount": 999},
        {"promptTokenCount": 100, "candidatesTokenCount": 10, "cachedContentTokenCount": 101},
    ],
)
def test_oversized_or_inconsistent_usage_is_an_accounting_anomaly(usage):
    payload = reply()
    payload["usageMetadata"] = usage
    with pytest.raises(ProviderFault, match="ACCOUNTING_ANOMALY"):
        choose(FakeHTTP(payload))


def config(**changes):
    return Settings(
        database_url="postgresql+psycopg://test:synthetic@localhost/test",
        session_secret="synthetic-gemini-test-secret-" * 3,
        _env_file=None,
        **changes,
    )


def policy(model):
    return ProviderPolicy(
        model=model,
        review_version="synthetic",
        verified_until=datetime.now(UTC) + timedelta(days=1),
        privacy_reviewed=True,
        storage_permitted=True,
        retention_days=7,
        confirmed_daily_credits=1000,
        confirmed_minute_credits=1000,
        maximum_cost_micro=25000,
        input_micro_per_million=300000,
        output_micro_per_million=2500000,
        bounded_model_billing=True,
    )


def test_server_selection_has_no_paid_fallback_or_double_model_reservation():
    settings = config(
        allow_live=True,
        llm_provider="gemini",
        gemini_api_key="synthetic-key",
        mistral_api_key="synthetic-key",
    )
    providers = ProviderSettings(settings)
    providers.policies = {name: policy(model) for name, model in MODELS.items()}
    assert set(providers.enabled()) == {"gemini"}
    settings.gemini_api_key = SecretStr("placeholder-not-configured")
    assert not providers.enabled() and not providers.available("mistral")
    settings.llm_provider = "mistral"
    assert set(providers.enabled()) == {"mistral"}
    with pytest.raises(ValidationError):
        config(llm_provider="arbitrary-model")
    assert not policy("gemini-2.5-pro").ready("gemini")
    assert (
        not policy(GEMINI_MODEL).model_copy(update={"bounded_model_billing": False}).ready("gemini")
    )


def test_gemini_real_gateway_records_header_only_key_and_settles_reported_usage(service, db):
    configure_live(service, db, "gemini")
    service.settings.mistral_api_key = SecretStr("synthetic-alternate-key")
    service.providers.policies["mistral"] = policy(MODELS["mistral"])
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == ENDPOINTS["gemini"]
        assert request.headers["x-goog-api-key"] == "synthetic-provider-key"
        assert not request.url.query and "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 0
        return httpx.Response(200, json=reply())

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "completed" and len(requests) == 1
        assert run.result["model_usage"]["reported_calls"] == 1
        assert run.result["counters"]["output_token_upper_bound"] == 1500
        money = list(
            session.scalars(select(BudgetAccount).where(BudgetAccount.unit == "usd_micro"))
        )
        assert all(account.reserved == 0 and account.spent == 20 for account in money)
        assert session.scalar(select(ProviderMinute.provider)) == "gemini"
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 1
        provider_accounts = list(
            session.scalars(
                select(BudgetAccount.owner_key).where(BudgetAccount.scope == "provider_day")
            )
        )
        assert "gemini" in provider_accounts and "mistral" not in provider_accounts


@pytest.mark.parametrize("failure", ["timeout", "403", "429", "usage", "invalid_action"])
def test_gemini_failure_has_no_retry_or_fallback_and_keeps_maximum_exposure(service, db, failure):
    configure_live(service, db, "gemini")
    service.settings.mistral_api_key = SecretStr("synthetic-alternate-key")
    service.providers.policies["mistral"] = policy(MODELS["mistral"])
    requests = []

    def handler(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic private response", request=request)
        if failure in {"403", "429"}:
            return httpx.Response(int(failure), json={"error": "synthetic"})
        payload = reply()
        if failure == "usage":
            payload["usageMetadata"]["promptTokenCount"] = 999999
        else:
            payload["candidates"][0]["content"]["parts"] = [{"text": "unsupported claim"}]
        return httpx.Response(200, json=payload)

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "partial" and len(requests) == 1
        if failure in {"403", "429", "usage"}:
            assert not session.get(RuntimeControl, "live_enabled").enabled
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 1
        for account in session.scalars(
            select(BudgetAccount).where(BudgetAccount.unit == "usd_micro")
        ):
            assert account.reserved == 0
            assert account.spent == (20 if failure == "invalid_action" else 5000)


def test_gemini_factory_capabilities_and_turnstile_gate(config, db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.turnstile import Turnstile

    config.llm_provider = "gemini"
    app = create_app(config)
    with TestClient(app, base_url="https://travel.test") as client:
        agent = app.state.agent
        assert isinstance(agent.model, GeminiActions)
        caps = client.get("/api/v1/capabilities").json()
        assert caps["llm_provider"] == "gemini" and caps["llm_model"] == GEMINI_MODEL
        assert caps["live_ai"] is False
        configure_live(agent, db, "gemini")
        agent.turnstile.verify = Turnstile.verify.__get__(agent.turnstile, Turnstile)
        agent.turnstile.client.close()
        agent.turnstile.client = httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "success": True,
                        "action": "live_ai",
                        "hostname": "travel.test",
                        "challenge_ts": datetime.now(UTC).isoformat(),
                    },
                )
            )
        )
        paid = []

        def model_response(request):
            paid.append(request)
            return httpx.Response(200, json=reply())

        agent.http.client.close()
        agent.http.client = httpx.Client(transport=httpx.MockTransport(model_response))
        monkeypatch.setattr(agent, "launch", lambda _: None)
        headers = {"Origin": "https://travel.test"}
        identity = client.post("/api/v1/sessions", headers=headers).json()
        headers["X-CSRF-Token"] = identity["csrf_token"]
        conversation = client.post("/api/v1/conversations", headers=headers, json={}).json()["id"]
        path = f"/api/v1/conversations/{conversation}/messages"
        body = {"message": "Synthetic Gemini request", "mode": "live"}
        headers["Idempotency-Key"] = "synthetic-gemini-http"
        assert client.post(path, headers=headers, json=body).json()["code"] == "TURNSTILE_REQUIRED"
        assert paid == []
        accepted = client.post(
            path, headers=headers | {"X-Turnstile-Token": "synthetic-proof"}, json=body
        )
        assert accepted.status_code == 202
        import uuid

        agent.execute(uuid.UUID(accepted.json()["run_id"]))
        assert len(paid) == 1 and str(paid[0].url) == ENDPOINTS["gemini"]
        assert client.get(accepted.json()["status_url"]).json()["status"] == "completed"
        assert client.post(path, headers=headers, json=body).json()["replayed"] is True
        assert len(paid) == 1
        assert "synthetic-provider-key" not in json.dumps(client.get("/api/v1/capabilities").json())


def test_gemini_schema_withholds_only_decoder_heavy_keywords():
    def keywords(value, parent=None):
        found = set()
        if isinstance(value, dict):
            for key, child in value.items():
                if parent not in {"properties", "$defs"}:
                    found.add(key)
                found |= keywords(child, key)
        elif isinstance(value, list):
            for item in value:
                found |= keywords(item)
        return found

    sent = keywords([d["parametersJsonSchema"] for d in declarations(tuple(SCHEMAS))])
    assert not sent & GEMINI_WITHHELD
    # Types, enums, required fields, numeric bounds and closed objects stay visible.
    assert {"type", "enum", "required", "minimum", "maximum", "additionalProperties"} <= sent
    # Field and definition names are never mistaken for keywords.
    plan = gemini_schema(compact(SCHEMAS["generate_or_optimize_itinerary"].model_json_schema()))
    assert {"start", "end", "place_id"} <= set(plan["$defs"]["Appointment"]["properties"])


def test_withheld_constraints_are_still_enforced_server_side():
    # The model no longer sees maxLength/maxItems/format, but its arguments are
    # revalidated against the full contract and rejected before any tool runs.
    for arguments in (
        {"query": "x" * 241},
        {"query": "history", "limit": 5, "exclude_ids": ["not-a-uuid"]},
    ):
        with pytest.raises(ValidationError):
            SCHEMAS["search_places"].model_validate(arguments)


def test_gemini_run_bound_allows_tools_then_a_final_decision(service, db):
    # Each Gemini call declares every tool, so its byte-based input bound is large.
    # The run bound must still leave room for the tool result to be explained.
    configure_live(service, db, "gemini")
    replies = iter(
        [
            reply("search_places", {"query": "history", "limit": 3}),
            reply("search_destinations", {"query": "Rome", "limit": 2}),
            reply("finish", None),
        ]
    )
    bounds = []

    def handler(request):
        bounds.append(len(request.content))
        return httpx.Response(200, json=next(replies))

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "completed", run.result
        counters = run.result["counters"]
        assert counters["llm_calls"] == 3 and counters["tools"] == 2
        # Three full-schema calls exceed the former 24,000 run bound but fit the new one.
        assert 24000 < counters["input_token_upper_bound"] <= 128000
        assert len(bounds) == 3


def test_instruction_supplies_today_and_itinerary_query_guidance():
    http = FakeHTTP(reply("search_places", {"query": "history"}))
    choose(http)
    text = http.calls[0]["systemInstruction"]["parts"][0]["text"]
    assert f"Today is {datetime.now(UTC).date().isoformat()}" in text
    assert "search_places first, then pass its candidate_ids" in text
    assert "no restaurants, food or viewpoints" in text
    assert "never repeat a call" in text


def test_server_context_reaches_the_model_and_mirrors_consent(service, db):
    configure_live(service, db, "gemini")
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=reply())

    service.http.client = httpx.Client(transport=httpx.MockTransport(handler))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    text = sent[0]["contents"][0]["parts"][0]["text"]
    observations = json.loads(text.split(": ", 1)[1])["observations"]
    context = observations[0]
    assert context["tool"] == "server_context"
    assert context["today"] == datetime.now(UTC).date().isoformat()
    # The admitted request gave no consent, so the mirror says so.
    assert context["user_consent"] == {"estimated_walking": False, "provisional_save": False}
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert service.context(run)["user_consent"]["estimated_walking"] is False


def test_run_contracts_accept_the_largest_gemini_run():
    # A run at the Gemini bounds must still serialize: a lower contract ceiling
    # turned GET /api/v1/runs/{id} into a 500 after a real four-call run.
    from app.agent import RUN_INPUT_BOUND
    from app.agent_contracts import Counters, ModelUsageSummary
    from app.agent_policy import CALL_INPUT_BOUND

    largest = RUN_INPUT_BOUND["gemini"]
    assert largest == 4 * CALL_INPUT_BOUND["gemini"]
    Counters(
        steps=12,
        llm_calls=4,
        tools=12,
        external_attempts=20,
        input_token_upper_bound=largest,
        output_token_upper_bound=6000,
    )
    ModelUsageSummary(
        reported_input_tokens=largest,
        reported_output_tokens=6000,
        reported_calls=4,
        unknown_calls=0,
        invalid_calls=0,
        http_attempted_calls=4,
        dispatch_recorded_calls=4,
        attempted_input_upper_bound=largest,
        attempted_output_upper_bound=6000,
        complete=True,
    )
