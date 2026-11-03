"""Operator-reviewed limits and storage rights; absent/expired configuration fails closed."""

import math
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import Settings

ProviderName = Literal["mistral", "gemini", "brave", "geoapify", "ors"]
CALL_CAPS = {"mistral": 4, "gemini": 4, "brave": 2, "geoapify": 13, "ors": 2}
MODEL = "mistral-small-2603"
GEMINI_MODEL = "gemini-2.5-flash"
MODELS = {"mistral": MODEL, "gemini": GEMINI_MODEL}


class ProviderPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_version: str = Field(min_length=1, max_length=60)
    verified_until: datetime
    privacy_reviewed: bool = False
    storage_permitted: bool = False
    durable_itinerary_storage_permitted: bool = False
    retention_days: int = Field(default=0, ge=0, le=7)
    confirmed_daily_credits: int = Field(default=0, ge=0, le=1000000)
    confirmed_minute_credits: int = Field(default=0, ge=0, le=10000)
    credits_per_call: int = Field(default=1, ge=1, le=64)
    maximum_cost_micro: int = Field(default=0, ge=0, le=25000)
    input_micro_per_million: int = Field(default=0, ge=0, le=10000000)
    output_micro_per_million: int = Field(default=0, ge=0, le=10000000)
    bounded_model_billing: bool = False
    model: str = MODEL

    @model_validator(mode="after")
    def aware(self) -> "ProviderPolicy":
        if self.verified_until.tzinfo is None:
            raise ValueError("Timezone required")
        return self

    def ready(self, provider: str) -> bool:
        now = datetime.now(UTC)
        if not (
            now < self.verified_until
            and self.privacy_reviewed
            and self.storage_permitted
            and self.retention_days == 7
            and self.confirmed_daily_credits > 0
            and self.confirmed_minute_credits > 0
        ):
            return False
        if (self.verified_until - now).days > 31:
            return False
        if provider in MODELS:
            bound = math.ceil(
                (
                    (16000 if provider == "gemini" else 8000) * self.input_micro_per_million
                    + 1500 * self.output_micro_per_million
                )
                / 1000000
                * 1.2
            )
            return (
                self.model == MODELS[provider]
                and self.bounded_model_billing
                and bound > 0
                and self.maximum_cost_micro >= bound
            )
        return provider != "ors" or self.credits_per_call == 64


class PolicyFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    providers: dict[ProviderName, ProviderPolicy] = Field(default_factory=dict)


class ProviderSettings:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.policies: dict[str, ProviderPolicy] = {}
        if settings.provider_policy_path:
            try:
                value = settings.provider_policy_path.read_bytes()
                if len(value) > 32768:
                    raise ValueError("Policy too large")
                self.policies = {
                    str(name): policy
                    for name, policy in PolicyFile.model_validate_json(value).providers.items()
                }
            except (OSError, ValueError):
                self.policies = {}

    def key(self, provider: str) -> str | None:
        name = {"ors": "ors_api_key"}.get(provider, provider + "_api_key")
        value = getattr(self.settings, name, None)
        return value.get_secret_value() if value else None

    def available(self, provider: str) -> bool:
        if provider in MODELS and provider != self.settings.llm_provider:
            return False
        policy = self.policies.get(provider)
        key = self.key(provider)
        return bool(
            self.settings.allow_live
            and policy
            and policy.ready(provider)
            and key
            and not key.lower().startswith(("replace", "placeholder", "your-"))
        )

    def enabled(self) -> dict[str, ProviderPolicy]:
        return {name: p for name, p in self.policies.items() if self.available(name)}
