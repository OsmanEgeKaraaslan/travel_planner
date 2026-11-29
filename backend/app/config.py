from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore", env_ignore_empty=True)

    database_url: str = Field(repr=False)
    session_secret: SecretStr
    database_url_file: Path | None = Field(default=None, repr=False)
    session_secret_file: Path | None = Field(default=None, repr=False)
    app_env: Literal["development", "production"] = "development"
    allowed_origin: str = "http://localhost:8000"
    cookie_secure: bool = True
    session_days: int = 30
    search_model_dir: Path | None = None
    frontend_dir: Path | None = None
    turnstile_secret_key_file: Path | None = Field(default=None, repr=False)
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None
    # Development-only escape hatch for local live-AI trials. Rejected in
    # production and for any non-loopback origin; quotas/budgets still apply.
    turnstile_disabled: bool = False
    # Development-only daily live-AI turn allowance for the local owner (default 3).
    # Also lifts the one-live-turn-per-minute rule and uses the invite-level daily
    # owner budget; global day/month budgets and concurrency are unchanged.
    local_live_turns: int | None = Field(default=None, ge=1, le=50)
    # Development-only daily caps for local evaluation runs: the global paid-provider
    # spend (USD micro-units, default 1,000,000 = $1) and outbound requests (default
    # 2,000). Rejected outside development on localhost; per-run and monthly caps stay.
    local_daily_budget_micro: int | None = Field(default=None, ge=1_000_000, le=5_000_000)
    local_daily_requests: int | None = Field(default=None, ge=2000, le=5000)
    allow_live: bool = False
    provider_policy_path: Path | None = None
    llm_provider: Literal["mistral", "gemini"] = "mistral"
    gemini_api_key: SecretStr | None = None
    mistral_api_key: SecretStr | None = None
    brave_api_key: SecretStr | None = None
    tavily_api_key: SecretStr | None = None
    # Operator-selected web search backend; the unselected one is never called.
    web_search_provider: Literal["brave", "tavily"] = "brave"
    geoapify_api_key: SecretStr | None = None
    ors_api_key: SecretStr | None = None
    tfl_api_key: SecretStr | None = None
    telemetry_enabled: bool = True
    embedding_cache_capacity: int = Field(default=256, ge=0, le=1024)
    embedding_cache_ttl_seconds: int = Field(default=600, ge=1, le=3600)
    db_pool_size: int = Field(default=5, ge=1, le=10)
    db_max_overflow: int = Field(default=20, ge=0, le=20)

    @model_validator(mode="before")
    @classmethod
    def mounted_secrets(cls, values: Any) -> Any:
        if isinstance(values, dict):
            values = dict(values)
            for name in ("database_url", "session_secret", "turnstile_secret_key"):
                path = values.get(name + "_file")
                if path:
                    if values.get(name):
                        raise ValueError("Choose a mounted secret or an inline value, not both")
                    try:
                        data = Path(path).read_bytes()
                        if not 1 <= len(data) <= 4096:
                            raise ValueError("Invalid mounted secret length")
                        values[name] = data.decode("utf-8").strip()
                    except (OSError, UnicodeError) as exc:
                        raise ValueError("Mounted secret unavailable") from exc
        return values

    @model_validator(mode="after")
    def validate_security(self) -> "Settings":
        if not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PostgreSQL with psycopg is required")
        if len(self.session_secret.get_secret_value()) < 32:
            raise ValueError("SESSION_SECRET must contain at least 32 characters")
        origin = urlsplit(self.allowed_origin)
        if origin.scheme not in {"http", "https"} or not origin.netloc:
            raise ValueError("ALLOWED_ORIGIN must be an HTTP origin")
        if origin.path or origin.query or origin.fragment or origin.username:
            raise ValueError("ALLOWED_ORIGIN must contain only scheme and authority")
        if not 1 <= self.session_days <= 30:
            raise ValueError("SESSION_DAYS must be between 1 and 30")
        if self.app_env == "production" and (not self.cookie_secure or origin.scheme != "https"):
            raise ValueError("Production requires secure cookies and HTTPS")
        if self.turnstile_disabled and (
            self.app_env != "development" or origin.hostname not in LOOPBACK_HOSTS
        ):
            raise ValueError("TURNSTILE_DISABLED is only allowed in development on localhost")
        if self.local_live_turns is not None and (
            self.app_env != "development" or origin.hostname not in LOOPBACK_HOSTS
        ):
            raise ValueError("LOCAL_LIVE_TURNS is only allowed in development on localhost")
        if (self.local_daily_budget_micro or self.local_daily_requests) and (
            self.app_env != "development" or origin.hostname not in LOOPBACK_HOSTS
        ):
            raise ValueError("LOCAL_DAILY_* caps are only allowed in development on localhost")
        return self
