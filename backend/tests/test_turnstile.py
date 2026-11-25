"""All Cloudflare/provider responses are synthetic; no external verification calls."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from agent_fixtures import actor, configure_live
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app.agent import AgentError
from app.agent_contracts import TurnInput
from app.agent_models import AgentRun
from app.config import Settings
from app.main import create_app
from app.models import Dispatch, Principal, Reservation
from app.turnstile import VERIFY_URL, Turnstile, TurnstileError


def settings(**changes):
    values = dict(
        database_url="postgresql+psycopg://test:synthetic@localhost/test",
        session_secret="synthetic-turnstile-tests-" * 3,
        allowed_origin="https://travel.test",
        turnstile_site_key="synthetic-public-sitekey",
        turnstile_secret_key="synthetic-private-secret",
    )
    return Settings(_env_file=None, **(values | changes))


def success(**changes):
    return (
        dict(
            success=True,
            hostname="travel.test",
            action="live_ai",
            challenge_ts=datetime.now(UTC).isoformat(),
        )
        | changes
    )


def verifier(handler, config=None):
    gate = Turnstile(config or settings())
    gate.client.close()
    gate.client = httpx.Client(transport=httpx.MockTransport(handler))
    return gate


@pytest.mark.parametrize(
    "change",
    [
        {"success": False, "error-codes": ["timeout-or-duplicate"]},
        {"success": "true"},
        {"hostname": "evil.test"},
        {"action": "login"},
        {"clock_offset": -360},
        {"clock_offset": 120},
        {"challenge_ts": "invalid"},
    ],
)
def test_rejected_proofs_fail_closed(change):
    change = dict(change)
    if "clock_offset" in change:
        change["challenge_ts"] = (
            datetime.now(UTC) + timedelta(seconds=change.pop("clock_offset"))
        ).isoformat()
    gate = verifier(lambda _: httpx.Response(200, json=success(**change)))
    try:
        with pytest.raises(TurnstileError):
            gate.verify("synthetic-proof", "network")
    finally:
        gate.close()


@pytest.mark.parametrize("kind", ["timeout", "redirect", "oversize", "malformed", "list"])
def test_cloudflare_failure_never_allows_a_request(kind):
    def handler(request):
        if kind == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if kind == "redirect":
            return httpx.Response(302, headers={"Location": "https://evil.test"})
        if kind == "oversize":
            return httpx.Response(200, content=b"x" * 4097)
        if kind == "list":
            return httpx.Response(200, json=[])
        return httpx.Response(200, content=b"not JSON")

    gate = verifier(handler)
    try:
        with pytest.raises(TurnstileError):
            gate.verify("synthetic-proof", "network")
    finally:
        gate.close()


@pytest.mark.parametrize("token", [None, "", "x" * 2049, "with space", "unicode-ş"])
def test_missing_invalid_proof_does_not_contact_cloudflare(token):
    gate = verifier(lambda _: pytest.fail("Invalid token reached network"))
    try:
        with pytest.raises(TurnstileError):
            gate.verify(token, "network")
    finally:
        gate.close()


def test_fixed_endpoint_and_bound_rate_limits():
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == VERIFY_URL and request.method == "POST"
        assert b"secret=" in request.content and b"response=" in request.content
        assert b"remoteip=" not in request.content
        return httpx.Response(200, json=success())

    gate = verifier(handler)
    try:
        for _ in range(10):
            gate.verify("synthetic-proof", "network")
        with pytest.raises(TurnstileError, match="RATE_LIMITED"):
            gate.verify("synthetic-proof", "network")
        assert len(requests) == 10
    finally:
        gate.close()


def test_placeholder_config_never_contacts_cloudflare():
    config = settings()
    config.turnstile_secret_key = SecretStr("placeholder-not-configured")
    gate = verifier(lambda _: pytest.fail("Placeholder contacted network"), config)
    try:
        assert not gate.configured
        with pytest.raises(TurnstileError, match="UNAVAILABLE"):
            gate.verify("proof", "network")
    finally:
        gate.close()


def real_gate(service, handler):
    service.turnstile.close()
    service.turnstile = verifier(handler, service.settings)


def test_live_gate_precedes_run_reservation_and_provider_call(service, db):
    configure_live(service, db)
    real_gate(service, lambda _: httpx.Response(200, json=success(success=False)))
    owner, conversation = actor(db)
    payload = TurnInput(message="Synthetic live request", mode="live")
    for token in (None, "synthetic-rejected-proof"):
        with pytest.raises(AgentError) as error:
            service.admit(
                owner, conversation, uuid.uuid4().hex, payload, "192.0.2.1", turnstile_token=token
            )
        assert error.value.status == 403
    with db() as session:
        for model in (AgentRun, Reservation, Dispatch):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_live_replay_needs_no_second_proof_and_quotas_still_apply(service, db):
    configure_live(service, db)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=success())

    real_gate(service, handler)
    owner, conversation = actor(db)
    payload = TurnInput(message="Synthetic live request", mode="live")
    first = service.admit(
        owner, conversation, "same-key", payload, "192.0.2.1", turnstile_token="synthetic-proof"
    )
    assert first[1]
    assert service.admit(owner, conversation, "same-key", payload, "192.0.2.1") == (first[0], False)
    assert len(requests) == 1
    with pytest.raises(AgentError) as conflict:
        service.admit(
            owner,
            conversation,
            "same-key",
            payload.model_copy(update={"message": "changed"}),
            "192.0.2.1",
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT" and len(requests) == 1
    with pytest.raises(AgentError) as concurrency:
        service.admit(
            owner, conversation, "new-key", payload, "192.0.2.1", turnstile_token="fresh-proof"
        )
    assert concurrency.value.code == "CONCURRENCY_LIMIT"
    assert len(requests) == 2


def test_local_admission_never_loads_turnstile(service, db):
    real_gate(service, lambda _: pytest.fail("Local request reached Cloudflare"))
    owner, conversation = actor(db)
    assert service.admit(owner, conversation, "local-key", TurnInput(message="local"), "192.0.2.1")[
        1
    ]


def test_http_direct_live_request_cannot_bypass_gate(config, db, monkeypatch):
    app = create_app(config)
    with TestClient(app, base_url="https://travel.test") as client:
        agent = app.state.agent
        configure_live(agent, db)
        real_gate(agent, lambda _: httpx.Response(200, json=success()))
        monkeypatch.setattr(agent, "launch", lambda _: None)
        headers = {"Origin": "https://travel.test"}
        session = client.post("/api/v1/sessions", headers=headers).json()
        headers["X-CSRF-Token"] = session["csrf_token"]
        conversation = client.post("/api/v1/conversations", headers=headers, json={}).json()["id"]
        headers["Idempotency-Key"] = "same-http-key"
        path = f"/api/v1/conversations/{conversation}/messages"
        body = {"message": "Synthetic live request", "mode": "live"}
        assert client.post(path, headers=headers, json=body).json()["code"] == "TURNSTILE_REQUIRED"
        assert (
            client.post(
                path, headers=headers | {"X-Turnstile-Token": "synthetic-proof"}, json=body
            ).status_code
            == 202
        )
        assert client.post(path, headers=headers, json=body).json()["replayed"] is True
        caps = client.get("/api/v1/capabilities").json()
        assert caps["turnstile"]["site_key"] == "synthetic-turnstile-site"
        assert "synthetic-turnstile-secret" not in json.dumps(caps)
        with db() as session:
            run = session.scalar(select(AgentRun))
            assert "synthetic-proof" not in json.dumps(run.request)
            assert session.scalar(select(func.count()).select_from(Dispatch)) == 0


@pytest.mark.parametrize("key", ["1x00000000000000000000AA", "2x0000000000000000000000000000000AA"])
def test_public_test_keys_are_rejected_in_production(key):
    config = settings(app_env="production")
    config.turnstile_secret_key = SecretStr(key)
    gate = verifier(lambda _: pytest.fail("Production test key reached network"), config)
    try:
        assert not gate.configured
        with pytest.raises(TurnstileError):
            gate.verify("synthetic-proof", "network")
    finally:
        gate.close()


def test_global_and_parallel_verification_limits():
    requests = []
    gate = verifier(lambda request: requests.append(request) or httpx.Response(200, json=success()))
    try:
        for i in range(30):
            gate.verify("synthetic-proof", f"network-{i}")
        with pytest.raises(TurnstileError, match="RATE_LIMITED"):
            gate.verify("synthetic-proof", "another-network")
        assert len(requests) == 30
        gate.attempts.clear()
        assert gate.admission.slots.acquire(blocking=False)
        assert gate.admission.slots.acquire(blocking=False)
        with pytest.raises(TurnstileError, match="RATE_LIMITED"):
            gate.verify("synthetic-proof", "another-network")
        gate.admission.slots.release()
        gate.admission.slots.release()
        assert len(requests) == 30
    finally:
        gate.close()


def test_consumed_proof_is_rejected_for_another_live_request(service, db):
    configure_live(service, db)
    consumed = set()

    def handler(request):
        body = request.content
        valid = body not in consumed
        consumed.add(body)
        return httpx.Response(200, json=success(success=valid))

    real_gate(service, handler)
    owner, conversation = actor(db)
    payload = TurnInput(message="Synthetic live request", mode="live")
    service.admit(owner, conversation, "first", payload, "192.0.2.1", turnstile_token="one-proof")
    with pytest.raises(AgentError) as error:
        service.admit(
            owner, conversation, "second", payload, "192.0.2.1", turnstile_token="one-proof"
        )
    assert error.value.code == "TURNSTILE_FAILED"
    with db() as session:
        assert session.scalar(select(func.count()).select_from(AgentRun)) == 1
        assert session.scalar(select(func.count()).select_from(Reservation)) == 1


def test_bypass_skips_network_but_default_still_fails_closed():
    def handler(_):
        pytest.fail("Bypassed verification reached Cloudflare")

    placeholders = dict(
        allowed_origin="http://localhost:8000",
        turnstile_site_key="placeholder-not-configured",
        turnstile_secret_key="placeholder-not-configured",
    )
    gate = verifier(handler, settings(**placeholders, turnstile_disabled=True))
    try:
        assert gate.bypassed and gate.ready and not gate.configured
        gate.verify(None, "192.0.2.1")
    finally:
        gate.close()
    gate = verifier(handler, settings(**placeholders))
    try:
        assert not gate.bypassed and not gate.ready
        with pytest.raises(TurnstileError, match="UNAVAILABLE"):
            gate.verify(None, "192.0.2.1")
    finally:
        gate.close()


def test_bypassed_live_admission_keeps_quotas(service, db):
    configure_live(service, db)
    service.settings.turnstile_disabled = True
    service.settings.turnstile_site_key = "placeholder-not-configured"
    service.settings.turnstile_secret_key = SecretStr("placeholder-not-configured")
    real_gate(service, lambda _: pytest.fail("Bypassed verification reached Cloudflare"))
    assert service.live_enabled()
    owner, conversation = actor(db)
    payload = TurnInput(message="Synthetic live request", mode="live")
    assert service.admit(owner, conversation, "bypass-key", payload, "192.0.2.1")[1]
    with pytest.raises(AgentError) as concurrency:
        service.admit(owner, conversation, "second-key", payload, "192.0.2.1")
    assert concurrency.value.code == "CONCURRENCY_LIMIT"


def test_capabilities_report_bypass_without_site_key(config, db):
    config.turnstile_disabled = True
    app = create_app(config)
    with TestClient(app, base_url="https://travel.test") as client:
        caps = client.get("/api/v1/capabilities").json()
    assert caps["turnstile"]["required_for_live"] is False
    assert caps["turnstile"]["site_key"] is None


def finish_runs(db):
    with db.begin() as session:
        for run in session.scalars(select(AgentRun)):
            run.status = "completed"


def live_turns_until_limit(service, db, attempts):
    owner, conversation = actor(db)
    payload = TurnInput(message="Synthetic live request", mode="live")
    admitted = 0
    for index in range(attempts):
        try:
            service.admit(owner, conversation, f"turn-{index}", payload, "192.0.2.1")
        except AgentError as exc:
            return admitted, exc.code
        admitted += 1
        finish_runs(db)
    return admitted, None


def test_default_live_allowance_is_one_turn_per_minute(service, db):
    configure_live(service, db)
    assert live_turns_until_limit(service, db, 3) == (1, "LIVE_TURN_LIMIT")


def test_local_live_turns_raise_daily_allowance_and_lift_minute_rule(service, db):
    configure_live(service, db)
    service.settings.local_live_turns = 4
    admitted, code = live_turns_until_limit(service, db, 6)
    assert (admitted, code) == (4, "LIVE_TURN_LIMIT")
    with db() as session:
        owner = session.scalar(select(AgentRun.principal_id))
        principal = session.get(Principal, owner)
        assert service.live_turn_limit(principal) == 4
