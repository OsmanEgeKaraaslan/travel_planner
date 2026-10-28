from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    database_url: str = Field(repr=False)
    session_secret: SecretStr
    app_env: Literal["development", "production"] = "development"
    allowed_origin: str = "http://localhost:8000"
    cookie_secure: bool = True
    session_days: int = 30
    search_model_dir: Path | None = None
    frontend_dir: Path | None = None
    allow_live: bool = False
    provider_policy_path: Path | None = None
    mistral_api_key: SecretStr | None = None
    brave_api_key: SecretStr | None = None
    geoapify_api_key: SecretStr | None = None
    ors_api_key: SecretStr | None = None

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
        return self
