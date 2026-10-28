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
