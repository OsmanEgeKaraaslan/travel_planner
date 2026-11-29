import pytest
from pydantic import ValidationError

from app.config import Settings


def test_production_security() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="sqlite://", session_secret="short", _env_file=None)
    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql+psycopg://localhost/test",
            session_secret="x" * 48,
            app_env="production",
            cookie_secure=False,
            _env_file=None,
        )


def test_secret_redaction() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://localhost/test",
        session_secret="sensitive" * 8,
        _env_file=None,
    )
    assert "sensitive" not in repr(settings)


@pytest.mark.parametrize("origin", ["*", "https://example.com/path", "https://a.test?key=x"])
def test_origin_must_be_exact(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql+psycopg://localhost/test",
            session_secret="x" * 48,
            allowed_origin=origin,
            _env_file=None,
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"app_env": "production", "allowed_origin": "https://travel.example"},
        {"allowed_origin": "https://travel.example"},
        {"allowed_origin": "http://192.0.2.10:8000"},
    ],
)
def test_turnstile_bypass_is_local_development_only(changes: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="TURNSTILE_DISABLED"):
        Settings(
            database_url="postgresql+psycopg://localhost/test",
            session_secret="x" * 48,
            turnstile_disabled=True,
            _env_file=None,
            **changes,
        )


@pytest.mark.parametrize(
    "origin", ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"]
)
def test_turnstile_bypass_allowed_on_loopback(origin: str) -> None:
    settings = Settings(
        database_url="postgresql+psycopg://localhost/test",
        session_secret="x" * 48,
        allowed_origin=origin,
        turnstile_disabled=True,
        _env_file=None,
    )
    assert settings.turnstile_disabled


def test_local_live_turns_is_local_development_only() -> None:
    base = dict(
        database_url="postgresql+psycopg://localhost/test", session_secret="x" * 48, _env_file=None
    )
    assert Settings(**base, local_live_turns=20).local_live_turns == 20
    for changes in (
        {"allowed_origin": "https://travel.example"},
        {"app_env": "production", "allowed_origin": "https://travel.example"},
    ):
        with pytest.raises(ValidationError, match="LOCAL_LIVE_TURNS"):
            Settings(**base, local_live_turns=20, **changes)
    with pytest.raises(ValidationError):
        Settings(**base, local_live_turns=51)


def test_local_daily_caps_are_local_development_only() -> None:
    base = dict(
        database_url="postgresql+psycopg://localhost/test", session_secret="x" * 48, _env_file=None
    )
    local = Settings(**base, local_daily_budget_micro=2_500_000, local_daily_requests=3000)
    assert (local.local_daily_budget_micro, local.local_daily_requests) == (2_500_000, 3000)
    with pytest.raises(ValidationError, match="LOCAL_DAILY"):
        Settings(
            **base, local_daily_budget_micro=2_500_000, allowed_origin="https://travel.example"
        )
    with pytest.raises(ValidationError):
        Settings(**base, local_daily_budget_micro=999_999)  # never below the default
    with pytest.raises(ValidationError):
        Settings(**base, local_daily_requests=9000)


def test_empty_environment_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_LIVE_TURNS", "")
    settings = Settings(
        database_url="postgresql+psycopg://localhost/test", session_secret="x" * 48, _env_file=None
    )
    assert settings.local_live_turns is None
