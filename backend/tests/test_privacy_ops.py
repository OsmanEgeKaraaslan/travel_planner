"""Erasure, read-only monitoring checks and pre-launch hardening. Disposable PostgreSQL."""

import json
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from agent_fixtures import actor
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from test_planning_persistence import planning_catalogue, request, saved  # noqa: F401

from app import release_ops
from app.agent_models import AgentRun, Conversation
from app.config import Settings
from app.erasure import purge
from app.main import create_app
from app.models import BrowserSession, BudgetAccount, Draft, Principal, Reservation
from app.ops_checks import database_checks
from app.planning_models import Itinerary, ItineraryVersion, PlanProposal
from app.planning_service import PlanningService

pytestmark = pytest.mark.integration
ORIGIN = "https://travel.test"


def plain_url(db) -> str:
    url = db.kw["bind"].url.render_as_string(hide_password=False)
    return url.replace("postgresql+psycopg:", "postgresql:", 1)


def owned_counts(db, owner):
    with db() as session:
        return {
            model.__tablename__: session.scalar(
                select(func.count()).select_from(model).where(model.principal_id == owner)
            )
            for model in (Itinerary, ItineraryVersion, PlanProposal, Draft, BrowserSession)
        }


def owner_with_trip(db, search):
    owner, _ = actor(db)
    saved(PlanningService(search), owner, request(search))
    with db.begin() as session:
        session.add(Draft(principal_id=owner, title="Synthetic draft"))
        session.add(
            BrowserSession(
                principal_id=owner,
                token_hash=uuid.uuid4().hex * 2,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    return owner


def test_purge_erases_only_ended_owners_after_their_runs_are_gone(planning_catalogue, db):  # noqa: F811
    revoked = owner_with_trip(db, planning_catalogue)
    expired = owner_with_trip(db, planning_catalogue)
    active = owner_with_trip(db, planning_catalogue)
    waiting = owner_with_trip(db, planning_catalogue)
    now = datetime.now(UTC)
    with db.begin() as session:
        session.execute(update(Principal).where(Principal.id == revoked).values(revoked_at=now))
        session.execute(
            update(Principal)
            .where(Principal.id.in_([expired, waiting]))
            .values(expires_at=now - timedelta(minutes=1))
        )
        # The API janitor deletes runs and checkpoints first; erasure must wait for it.
        session.add(
            AgentRun(
                principal_id=waiting,
                conversation_id=session.scalar(
                    select(Conversation.id).where(Conversation.principal_id == waiting)
                ),
                network_key="synthetic",
                request_key="synthetic-key",
                request_hash="0" * 64,
                request={"task": "search_destinations", "arguments": {}},
                mode="local",
                status="completed",
                deadline=now,
            )
        )

    result = purge(plain_url(db))

    assert result["principals_erased"] == 2
    for owner in (revoked, expired):
        assert set(owned_counts(db, owner).values()) == {0}
    assert owned_counts(db, active)["itineraries"] == 1
    assert owned_counts(db, active)["itinerary_versions"] == 1
    assert owned_counts(db, waiting)["itineraries"] == 1
    with db() as session:
        # Opaque principal rows stay for accounting references; they hold no content.
        assert session.get(Principal, revoked) is not None
    assert purge(plain_url(db))["principals_erased"] == 0


def test_purge_removes_expired_unsaved_proposals_for_active_owners(planning_catalogue, db):  # noqa: F811
    owner, _ = actor(db)
    proposal = PlanningService(planning_catalogue).propose(owner, request(planning_catalogue))
    with db.begin() as session:
        session.execute(
            update(PlanProposal)
            .where(PlanProposal.id == proposal.id)
            .values(expires_at=datetime.now(UTC) - timedelta(days=2))
        )
    assert purge(plain_url(db))["expired_proposals"] == 1
    assert owned_counts(db, owner)["plan_proposals"] == 0


def test_database_checks_report_counts_only_and_flag_problems(db):
    statuses = {c["name"]: c["status"] for c in database_checks(plain_url(db))}
    assert statuses["schema"] == "ok"
    assert statuses["spend_day"] == statuses["stuck_reservations"] == "ok"
    assert statuses["erasure_backlog"] == "ok"
    assert statuses["catalogue_age_days"] == "warn"  # Empty synthetic catalogue.

    now = datetime.now(UTC)
    owner, _ = actor(db)
    with db.begin() as session:
        session.add(
            BudgetAccount(
                scope="global_day",
                owner_key="global",
                period_start=now - timedelta(hours=1),
                period_end=now + timedelta(hours=23),
                unit="usd_micro",
                cap=1000,
                spent=900,
                reserved=0,
            )
        )
        session.add(
            Reservation(
                principal_id=owner,
                key="synthetic-stuck",
                request_hash="0" * 64,
                pricing_version="synthetic",
                lease_expires_at=now - timedelta(hours=1),
            )
        )
        session.add(Draft(principal_id=owner, title="Leftover"))
        session.execute(
            update(Principal)
            .where(Principal.id == owner)
            .values(revoked_at=now - timedelta(days=3))
        )
    results = database_checks(plain_url(db))
    by_name = {c["name"]: c for c in results}
    assert by_name["spend_day"]["status"] == "warn" and by_name["spend_day"]["value"] == 0.9
    assert by_name["stuck_reservations"]["value"] == 1
    assert by_name["erasure_backlog"]["value"] == 1
    assert str(owner) not in json.dumps(results)


def test_ops_cli_prints_only_safe_json(db, tmp_path, monkeypatch, capsys):
    secret = tmp_path / "url"
    secret.write_text(plain_url(db))
    monkeypatch.setenv("MIGRATION_DATABASE_URL_FILE", str(secret))
    monkeypatch.setenv("BACKUP_DATABASE_URL_FILE", str(secret))
    for command in ("purge", "check"):
        monkeypatch.setattr(sys, "argv", ["release_ops", command])
        release_ops.main()
        output = capsys.readouterr().out
        assert json.loads(output)
        assert plain_url(db) not in output and "password" not in output.lower()
    secret.write_text("postgresql://nobody:synthetic-wrong@127.0.0.1:1/none_test")
    monkeypatch.setattr(sys, "argv", ["release_ops", "check"])
    with pytest.raises(SystemExit):
        release_ops.main()
    failure = json.loads(capsys.readouterr().out)
    assert failure == {
        "code": "MAINTENANCE_FAILED",
        "operation": "check",
        "error_type": failure["error_type"],
    }
    assert "synthetic-wrong" not in json.dumps(failure)


def app_for(db, **overrides):
    return create_app(
        Settings(
            database_url=str(db.kw["bind"].url.render_as_string(hide_password=False)),
            session_secret="test-secret-" * 5,
            allowed_origin=ORIGIN,
            cookie_secure=True,
            _env_file=None,
            **overrides,
        )
    )


def test_new_sessions_are_rate_limited_per_address_but_reuse_is_not(db):
    application = app_for(db)
    with TestClient(application, base_url=ORIGIN) as client:
        first = client.post("/api/v1/sessions", headers={"origin": ORIGIN})
        assert first.status_code == 201
        for _ in range(9):
            client.cookies.clear()
            assert client.post("/api/v1/sessions", headers={"origin": ORIGIN}).status_code == 201
        client.cookies.clear()
        limited = client.post("/api/v1/sessions", headers={"origin": ORIGIN})
        assert limited.status_code == 429
        assert limited.json()["code"] == "SESSION_LIMIT"
        client.cookies.set("travel_session", first.cookies["travel_session"])
        assert client.post("/api/v1/sessions", headers={"origin": ORIGIN}).status_code == 201
    with db() as session:
        assert session.scalar(select(func.count()).select_from(Principal)) == 10


def test_production_app_does_not_serve_api_documentation(db):
    client = TestClient(app_for(db, app_env="production"), base_url=ORIGIN)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    assert TestClient(app_for(db), base_url=ORIGIN).get("/openapi.json").status_code == 200
