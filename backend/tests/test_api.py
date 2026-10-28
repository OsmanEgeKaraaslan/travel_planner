from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.config import Settings
from app.main import SCHEMA_REVISION, create_app
from app.models import BrowserSession, Draft

pytestmark = pytest.mark.integration
ORIGIN = "https://travel.test"


@pytest.fixture
def application(db):
    return create_app(
        Settings(
            database_url=str(db.kw["bind"].url.render_as_string(hide_password=False)),
            session_secret="test-secret-" * 5,
            allowed_origin=ORIGIN,
            cookie_secure=True,
            _env_file=None,
        )
    )


def session(client):
    response = client.post("/api/v1/sessions", headers={"origin": ORIGIN})
    assert response.status_code == 201
    return {"origin": ORIGIN, "x-csrf-token": response.json()["csrf_token"]}


def test_health_and_safe_errors(application, db):
    with TestClient(application, base_url=ORIGIN) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/capabilities").json()["live_ai"] is False
        with db.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num='wrong'"))
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["request_id"] == response.headers["x-request-id"]


def test_database_unavailable():
    app = create_app(
        Settings(
            database_url="postgresql+psycopg://x:x@127.0.0.1:1/missing",
            session_secret="x" * 48,
            _env_file=None,
        )
    )
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503
        failed = client.post("/api/v1/sessions", headers={"origin": "http://localhost:8000"})
        assert failed.status_code == 503
        assert "x:x" not in failed.text and "psycopg" not in failed.text


def test_owned_resource_csrf_and_revocation(application, db):
    with (
        TestClient(application, base_url=ORIGIN) as first,
        TestClient(
            application,
            base_url=ORIGIN,
        ) as second,
    ):
        headers = session(first)
        token = first.cookies.get("travel_session")
        assert token
        cookie_header = first.post("/api/v1/sessions", headers={"origin": ORIGIN}).headers
        # Session reload reuses identity and does not create another bearer token.
        assert "set-cookie" not in cookie_header
        created = first.post(
            "/api/v1/drafts", json={"title": "Synthetic trip idea"}, headers=headers
        )
        assert created.status_code == 201
        path = "/api/v1/drafts/" + created.json()["id"]
        assert first.get(path).status_code == 200
        assert (
            first.post(
                "/api/v1/drafts", json={"title": "No CSRF"}, headers={"origin": ORIGIN}
            ).status_code
            == 403
        )
        assert (
            first.post(
                "/api/v1/drafts",
                json={"title": "Bad origin"},
                headers={**headers, "origin": "https://evil.test"},
            ).status_code
            == 403
        )
        session(second)
        assert second.get(path).status_code == 404
        assert (
            first.post(
                "/api/v1/drafts", json={"title": "x", "owner": "fake"}, headers=headers
            ).status_code
            == 422
        )
        assert first.post("/api/v1/drafts", content="x" * 32769, headers=headers).status_code == 413
        with db() as connection:
            row = connection.scalar(select(BrowserSession))
            assert row.token_hash != token and len(row.token_hash) == 64
        assert first.delete("/api/v1/session", headers=headers).status_code == 204
        first.cookies.set("travel_session", token)
        assert first.get(path).status_code == 401
        with db() as connection:
            assert connection.scalar(select(Draft)) is None


def test_expired_session(application, db):
    with TestClient(application, base_url=ORIGIN) as client:
        session(client)
        with db.begin() as connection:
            row = connection.scalar(select(BrowserSession))
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert client.get("/api/v1/drafts/00000000-0000-0000-0000-000000000001").status_code == 401


def test_secure_cookie(application):
    with TestClient(application, base_url=ORIGIN) as client:
        response = client.post("/api/v1/sessions", headers={"origin": ORIGIN})
        cookie = response.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_missing_extension_fails_readiness(application, monkeypatch):
    from unittest.mock import MagicMock

    # Extension-dependent columns prohibit dropping vector without destroying tables.
    # Simulate only the probe result; real vector operations are covered in test_schema.
    probe = MagicMock()
    probe.__enter__.return_value.scalar.side_effect = [SCHEMA_REVISION, None]
    monkeypatch.setattr(application.state.engine, "connect", lambda: probe)
    with TestClient(application, base_url=ORIGIN) as client:
        assert client.get("/health/ready").status_code == 503
