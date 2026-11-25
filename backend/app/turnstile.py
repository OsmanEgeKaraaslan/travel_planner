"""Bounded, fail-closed Turnstile verification before live admission."""

import json
import threading
import time
from collections import deque
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.search_limits import SearchAdmission

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
ACTION = "live_ai"


class TurnstileError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code
        super().__init__(code)


class Turnstile:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = httpx.Client(
            timeout=httpx.Timeout(3, connect=1),
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=2),
        )
        self.admission = SearchAdmission(settings.session_secret.get_secret_value(), per_minute=10)
        self.attempts: deque[float] = deque()
        self.lock = threading.Lock()

    @property
    def bypassed(self) -> bool:
        # Settings validation already restricts this to development on loopback.
        return self.settings.turnstile_disabled and self.settings.app_env == "development"

    @property
    def ready(self) -> bool:
        """Whether live admission can proceed past the human-verification gate."""
        return self.bypassed or self.configured

    @property
    def configured(self) -> bool:
        secret = self.settings.turnstile_secret_key
        values = (self.settings.turnstile_site_key, secret.get_secret_value() if secret else None)
        if self.settings.app_env == "production" and any(
            value and value.startswith(("1x000000", "2x000000", "3x000000")) for value in values
        ):
            return False  # Cloudflare's public test keys must never protect production.
        return all(
            value and not value.lower().startswith(("placeholder", "replace", "your-"))
            for value in values
        )

    def close(self) -> None:
        self.client.close()

    def verify(self, token: str | None, network: str) -> None:
        if self.bypassed:
            return  # Local development only; no network call, no proof needed.
        if not self.configured:
            raise TurnstileError(503, "TURNSTILE_UNAVAILABLE")
        if not token or len(token) > 2048 or not token.isascii() or any(c.isspace() for c in token):
            raise TurnstileError(403, "TURNSTILE_REQUIRED")
        if not self.admission.admit(network):
            raise TurnstileError(429, "TURNSTILE_RATE_LIMITED")
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 30:
                raise TurnstileError(429, "TURNSTILE_RATE_LIMITED")
            self.attempts.append(now)
        if not self.admission.slots.acquire(blocking=False):
            raise TurnstileError(429, "TURNSTILE_RATE_LIMITED")
        try:
            secret = self.settings.turnstile_secret_key
            assert secret is not None
            with self.client.stream(
                "POST",
                VERIFY_URL,
                data={
                    "secret": secret.get_secret_value(),
                    "response": token,
                },
                headers={"Accept": "application/json"},
            ) as response:
                if response.status_code != 200:
                    raise TurnstileError(503, "TURNSTILE_UNAVAILABLE")
                until = time.monotonic() + 4
                data = bytearray()
                for block in response.iter_bytes():
                    data.extend(block)
                    if len(data) > 4096 or time.monotonic() >= until:
                        raise TurnstileError(503, "TURNSTILE_UNAVAILABLE")
                value = json.loads(data)
            if not isinstance(value, dict) or value.get("success") is not True:
                raise TurnstileError(403, "TURNSTILE_FAILED")
            if (
                value.get("action") != ACTION
                or value.get("hostname") != urlsplit(self.settings.allowed_origin).hostname
            ):
                raise TurnstileError(403, "TURNSTILE_FAILED")
            stamp = datetime.fromisoformat(value.get("challenge_ts", "").replace("Z", "+00:00"))
            if (
                stamp.tzinfo is None
                or not -30 <= (datetime.now(UTC) - stamp).total_seconds() <= 300
            ):
                raise TurnstileError(403, "TURNSTILE_FAILED")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            raise TurnstileError(503, "TURNSTILE_UNAVAILABLE") from None
        finally:
            self.admission.slots.release()
