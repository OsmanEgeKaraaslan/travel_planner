"""Provider failure tests use only original synthetic JSON and HTTP MockTransport."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from agent_fixtures import actor, admit, configure_live
from sqlalchemy import func, select

from app.agent import AgentError, RunGuard
from app.agent_contracts import TurnInput
from app.agent_maintenance import prune, purge_revoked
from app.agent_models import AgentRun, ProviderMinute, ToolExecution
from app.demo import generate, load
from app.models import (
    Allocation,
    BudgetAccount,
    Dispatch,
    LedgerEvent,
    Principal,
    Reservation,
    RuntimeControl,
)
from app.provider_http import ProviderFault

pytestmark = pytest.mark.integration


def test_budget_denial_rolls_back_admission_and_never_calls_provider(service, db):
    configure_live(service, db)
    now = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    with db.begin() as session:
        session.add(
            BudgetAccount(
                scope="global_day",
                owner_key="global",
                period_start=now,
                period_end=now + timedelta(days=1),
                unit="usd_micro",
                cap=1000000,
                spent=1000000,
                reserved=0,
            )
        )
    owner, conversation = actor(db)
    with pytest.raises(AgentError) as error:
        service.admit(
            owner, conversation, "denied", TurnInput(message="hello", mode="live"), "192.0.2.1"
        )
    assert error.value.code == "BUDGET_DENIED"
    with db() as session:
        assert session.scalar(select(func.count()).select_from(AgentRun)) == 0
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0
        assert session.scalar(select(func.count()).select_from(BudgetAccount)) == 1


@pytest.mark.parametrize("missing", ["storage", "privacy", "expired", "quota", "placeholder"])
def test_provider_rights_and_account_gates(service, db, missing):
    configure_live(service, db)
    policy = service.providers.policies["mistral"]
    if missing == "storage":
        policy.storage_permitted = False
    if missing == "privacy":
        policy.privacy_reviewed = False
    if missing == "expired":
        policy.verified_until = datetime.now(UTC) - timedelta(seconds=1)
    if missing == "quota":
        policy.confirmed_daily_credits = 0
    if missing == "placeholder":
        from pydantic import SecretStr

        service.settings.mistral_api_key = SecretStr("placeholder-not-configured")
    assert not service.providers.available("mistral")
    owner, conversation = actor(db)
    with pytest.raises(AgentError) as error:
        service.admit(
            owner, conversation, "no-gate", TurnInput(message="hello", mode="live"), "192.0.2.1"
        )
    assert error.value.code == "UNSUPPORTED"


def test_kill_switch_after_admission_releases_undispatched_money(service, db):
    configure_live(service, db)
    run_id, _, _ = admit(service, db, task="auto", mode="live")
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Kill switch bypassed"))
    )
    with db.begin() as session:
        session.get(RuntimeControl, "live_enabled").enabled = False
    service.execute(run_id)
    with db() as session:
        assert session.get(AgentRun, run_id).status == "partial"
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0
        assert all(a.spent == a.reserved == 0 for a in session.scalars(select(BudgetAccount)))


@pytest.mark.parametrize(
    "failure", ["timeout", "rate", "redirect", "encoding", "large", "malformed"]
)
def test_http_failures_charge_worst_case_and_never_retry(service, db, failure):
    configure_live(service, db)
    calls = []

    def response(request):
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic timeout")
        if failure == "rate":
            return httpx.Response(429, json={"error": "synthetic rate limit"})
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})
        if failure == "encoding":
            return httpx.Response(
                200,
                headers={"content-type": "application/json", "content-encoding": "synthetic"},
                content=b"{}",
            )
        if failure == "large":
            return httpx.Response(
                200, headers={"content-type": "application/json"}, content=b" " * 1000001
            )
        return httpx.Response(
            200, headers={"content-type": "application/json"}, content=b"{bad json"
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    run_id, _, _ = admit(service, db, task="auto", mode="live")
    guard = RunGuard(service, run_id, True)
    with pytest.raises(ProviderFault):
        service.http.call(guard, "mistral", "mistral", body={})
    assert len(calls) == 1
    service.budgets.finish(db_run_reservation(db, run_id))
    with db() as session:
        accounts = list(session.scalars(select(BudgetAccount)))
        assert all(a.reserved == 0 for a in accounts)
        assert all(a.spent == 3000 for a in accounts if a.unit == "usd_micro")


def db_run_reservation(db, run_id):
    with db() as session:
        return session.get(AgentRun, run_id).reservation_id


def test_dispatched_unknown_call_is_not_replayed_after_crash(service, db):
    configure_live(service, db)
    run_id, _, _ = admit(service, db, task="auto", mode="live")
    reservation = db_run_reservation(db, run_id)
    with db() as session:
        amounts = {
            a.id: (3000 if a.unit == "usd_micro" else 1)
            for a in session.scalars(
                select(BudgetAccount)
                .join(Allocation, Allocation.account_id == BudgetAccount.id)
                .where(Allocation.reservation_id == reservation)
            )
        }
    service.budgets.dispatch(reservation, "external:0", amounts)
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Uncertain call replayed"))
    )
    with pytest.raises(ProviderFault) as error:
        service.http.call(RunGuard(service, run_id, True), "mistral", "mistral", body={})
    assert error.value.code == "REPLAY_DENIED"
    assert service.recover() == 1
    assert service.recover() == 0
    with db() as session:
        assert session.get(AgentRun, run_id).status == "interrupted"
        assert all(a.reserved == 0 for a in session.scalars(select(BudgetAccount)))
        assert all(
            a.spent == 3000
            for a in session.scalars(select(BudgetAccount).where(BudgetAccount.unit == "usd_micro"))
        )


def test_token_limit_prevents_request_and_external_attempt_cap(service, db):
    configure_live(service, db)
    owner, conversation = actor(db)
    run_id, _ = service.admit(
        owner, conversation, "large-token", TurnInput(message="界" * 4000, mode="live"), "192.0.2.1"
    )
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Token limit bypassed"))
    )
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.result["code"] == "TOKEN_LIMIT"
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0
    another, _, _ = admit(service, db, mode="live", task="search_destinations")
    guard = RunGuard(service, another, True)
    guard.external_count = 20
    with pytest.raises(ProviderFault) as error:
        service.http.call(guard, "mistral", "mistral", body={})
    assert error.value.code == "EXTERNAL_LIMIT"


def test_circuit_breaker_stops_repeated_errors(service, db):
    configure_live(service, db)
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    calls = []
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                calls.append(request)
                or httpx.Response(503, json={"error": "synthetic unavailable"})
            )
        )
    )
    guard = RunGuard(service, run_id, True)
    for _ in range(3):
        with pytest.raises(ProviderFault):
            service.http.call(guard, "mistral", "mistral", body={})
    with pytest.raises(ProviderFault) as error:
        service.http.call(guard, "mistral", "mistral", body={})
    assert error.value.code == "CIRCUIT_OPEN" and len(calls) == 3


def test_cancel_inflight_preserves_uncertain_exposure(service, db):
    configure_live(service, db)
    run_id, _, _ = admit(service, db, mode="live", task="auto")

    def response(request):
        with db.begin() as session:
            session.get(AgentRun, run_id).cancel_requested = True
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": []}}]})

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    service.execute(run_id)
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.status == "cancelled"
        assert run.result["counters"]["llm_calls"] == 1
        assert all(
            a.spent == 3000 and a.reserved == 0
            for a in session.scalars(select(BudgetAccount).where(BudgetAccount.unit == "usd_micro"))
        )


def test_model_cannot_publish_invented_facts_or_arbitrary_tools(service, db):
    configure_live(service, db)
    calls = []

    def response(request):
        assert "synthetic-provider-key" not in request.content.decode()
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "Invented claim: tickets are available and secret is stolen",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "select_tool",
                                        "arguments": json.dumps(
                                            {"tool": "shell", "arguments": {"command": "cat .env"}}
                                        ),
                                    }
                                }
                            ],
                        }
                    }
                ]
            },
        )

    service.http.client = httpx.Client(transport=httpx.MockTransport(response))
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    service.execute(run_id)
    with db() as session:
        result = session.get(AgentRun, run_id).result
        assert result["code"] == "INVALID_MODEL_ACTION"
        assert "Invented claim" not in json.dumps(result)
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 0


def test_prune_and_revocation_remove_private_content_but_keep_accounting(service, db):
    run_id, owner, _ = admit(service, db)
    service.execute(run_id)
    with db.begin() as session:
        session.get(AgentRun, run_id).finished_at = datetime.now(UTC) - timedelta(days=8)
    report = prune(service.sessions, service.settings.database_url)
    assert report["run_payloads_redacted"] == 1
    with db() as session:
        run = session.get(AgentRun, run_id)
        assert run.request == {"redacted": True} and run.result["code"] == "RETENTION_EXPIRED"
        assert session.scalar(select(func.count()).select_from(ToolExecution)) == 0
    with db.begin() as session:
        session.get(Principal, owner).revoked_at = datetime.now(UTC)
    assert purge_revoked(service.sessions, service.settings.database_url) == 1
    with db() as session:
        assert session.get(AgentRun, run_id) is None


def test_static_demo_generation_and_reads_have_no_live_path(service, db, tmp_path):
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Demo attempted network"))
    )
    payload = generate(service.tools)
    assert len(payload["scenarios"]) == 3 and payload["live_execution"] is False
    inventory = payload["scenarios"][2]["result"]["data"]["options"][0]
    assert (
        inventory["availability"]["evidence"] == "unknown" and inventory["price"]["value"] is None
    )
    path = tmp_path / "demo.json"
    path.write_text(json.dumps(payload))
    assert load(path) == payload


def test_rolling_credit_quota_counts_previous_admission_day(service, db):
    configure_live(service, db)
    run_id, owner, _ = admit(service, db, mode="live", task="auto")
    now = datetime.now(UTC)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with db.begin() as session:
        old = BudgetAccount(
            scope="provider_day",
            owner_key="mistral",
            period_start=day - timedelta(days=1),
            period_end=day,
            unit="credit",
            cap=1000,
            spent=800,
            reserved=0,
        )
        reservation = Reservation(
            principal_id=owner,
            key="synthetic-previous-day",
            request_hash="0" * 64,
            pricing_version="synthetic-v1",
            state="settled",
            lease_expires_at=now - timedelta(hours=1),
        )
        session.add_all([old, reservation])
        session.flush()
        session.add(
            Allocation(account_id=old.id, reservation_id=reservation.id, amount=800, consumed=800)
        )
        session.add(
            LedgerEvent(
                account_id=old.id,
                reservation_id=reservation.id,
                event_key="historical-consume",
                kind="consume",
                amount=800,
                created_at=now - timedelta(hours=1),
            )
        )
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Rolling quota bypassed"))
    )
    with pytest.raises(ProviderFault) as error:
        service.http.call(RunGuard(service, run_id, True), "mistral", "mistral", body={})
    assert error.value.code == "RATE_LIMITED"
    with db() as session:
        assert session.scalar(select(func.count()).select_from(Dispatch)) == 0


def test_minute_boundary_does_not_reset_provider_limit(service, db):
    configure_live(service, db)
    run_id, _, _ = admit(service, db, mode="live", task="auto")
    previous = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    with db.begin() as session:
        session.add(ProviderMinute(provider="mistral", period=previous, requests=800, failures=0))
    service.http.client = httpx.Client(
        transport=httpx.MockTransport(lambda _: pytest.fail("Minute boundary bypassed"))
    )
    with pytest.raises(ProviderFault) as error:
        service.http.call(RunGuard(service, run_id, True), "mistral", "mistral", body={})
    assert error.value.code == "RATE_LIMITED"
    with db() as session:
        assert session.get(RuntimeControl, "live_enabled").enabled
