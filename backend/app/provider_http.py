"""The only Phase 4 external HTTP boundary. No arbitrary hosts, redirects or retries."""

import json
import logging
import math
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.agent_models import AgentRun, ProviderMinute
from app.agent_policy import ProviderSettings
from app.budgets import BudgetError, Budgets, Conflict
from app.model_usage import ModelUsage
from app.models import Allocation, BudgetAccount, Dispatch, RuntimeControl
from app.telemetry import DISABLED, Telemetry, observed

ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
    "mistral": "https://api.mistral.ai/v1/chat/completions",
    "brave": "https://api.search.brave.com/res/v1/web/search",
    "tavily": "https://api.tavily.com/search",
    "geoapify": "https://api.geoapify.com/v2/places",
    "ors_walk_legs": "https://api.heigit.org/openrouteservice/v2/directions/foot-walking/json",
    "ors_drive_legs": "https://api.heigit.org/openrouteservice/v2/directions/driving-car/json",
    "ors_walk_matrix": "https://api.heigit.org/openrouteservice/v2/matrix/foot-walking",
    "ors_drive_matrix": "https://api.heigit.org/openrouteservice/v2/matrix/driving-car",
    # Only four validated coordinates are ever formatted into this fixed template.
    "tfl": "https://api.tfl.gov.uk/Journey/JourneyResults/{:.6f},{:.6f}/to/{:.6f},{:.6f}",
}


# TfL journey planning routinely takes 3-8+ s (measured live); others keep 8 s.
# Gemini structured answers over ~30 candidates exceeded 8 s in 5 of 36 live calls
# (2026-11-26); runs have a 90 s deadline, so 20 s still leaves room to finish.
READ_TIMEOUT_S = {"tfl": 12, "gemini": 20}
# 3 s connects to Gemini timed out twice in one evaluation (2026-11-26) and failed those
# runs outright; a connect timeout means nothing was sent, so waiting longer is safe.
CONNECT_TIMEOUT_S = 6


class ProviderFault(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Guard(Protocol):
    run_id: uuid.UUID
    external_count: int
    live: bool

    def check(self) -> None: ...


class RedactedHTTP(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = "External HTTP activity (request details omitted)"
        record.args = ()
        return True


class PaidHTTP:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        settings: ProviderSettings,
        client: httpx.Client | None = None,
        *,
        telemetry: Telemetry = DISABLED,
    ):
        self.sessions, self.settings = sessions, settings
        self.telemetry = telemetry
        self.budgets = Budgets(sessions)
        self.client = client or httpx.Client(follow_redirects=False, trust_env=False)
        for logger in ("httpx", "httpcore"):
            logging.getLogger(logger).addFilter(RedactedHTTP())

    @observed("provider.call")
    def call(
        self,
        guard: Guard,
        provider: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        actual_model_cost: Callable[[dict[str, Any]], int | None] | None = None,
        model_usage: ModelUsage | None = None,
        path: tuple[float, ...] | None = None,
    ) -> dict[str, Any]:
        span = self.telemetry.current()
        span.set(provider=provider)
        url = ENDPOINTS.get(endpoint, "")
        if (endpoint == "tfl") != (path is not None):
            raise ProviderFault("UNSUPPORTED")
        if path is not None:
            # Only finite WGS84 lat/lon pairs may fill the fixed template; nothing else.
            if len(path) != 4 or not all(
                isinstance(v, float | int) and math.isfinite(v) for v in path
            ):
                raise ProviderFault("UNSUPPORTED")
            if any(abs(v) > 90 for v in path[0::2]) or any(abs(v) > 180 for v in path[1::2]):
                raise ProviderFault("UNSUPPORTED")
            url = url.format(*path)
        guard.check()
        if not self.settings.available(provider):
            raise ProviderFault("UNSUPPORTED")
        if endpoint not in ENDPOINTS or (not endpoint.startswith("ors_") and endpoint != provider):
            raise ProviderFault("UNSUPPORTED")
        if endpoint.startswith("ors_") and provider != "ors":
            raise ProviderFault("UNSUPPORTED")
        if guard.external_count >= 20:
            raise ProviderFault("EXTERNAL_LIMIT")
        policy = self.settings.policies[provider]
        key = self.settings.key(provider)
        logical_key = f"external:{guard.external_count}"
        guard.external_count += 1
        with self.sessions.begin() as db:
            run = db.get(AgentRun, guard.run_id)
            if not run or run.mode != "live" or not run.reservation_id:
                raise ProviderFault("BUDGET_DENIED")
            control = db.scalar(
                select(RuntimeControl)
                .where(RuntimeControl.name == "live_enabled")
                .with_for_update()
            )
            if not control or not control.enabled:
                raise ProviderFault("LIVE_DISABLED")
            self.budgets.locked_reservation(db, run.reservation_id)
            if db.scalar(
                select(Dispatch.id).where(
                    Dispatch.reservation_id == run.reservation_id, Dispatch.key == logical_key
                )
            ):
                raise ProviderFault("REPLAY_DENIED")
            minute = datetime.now(UTC).replace(second=0, microsecond=0)
            db.execute(
                insert(ProviderMinute)
                .values(provider=provider, period=minute, requests=0, failures=0)
                .on_conflict_do_nothing()
            )
            usage = db.scalar(
                select(ProviderMinute)
                .where(ProviderMinute.provider == provider, ProviderMinute.period == minute)
                .with_for_update()
            )
            assert usage
            recent_failures = (
                db.scalar(
                    select(func.sum(ProviderMinute.failures)).where(
                        ProviderMinute.provider == provider,
                        ProviderMinute.period >= minute - timedelta(minutes=1),
                    )
                )
                or 0
            )
            if recent_failures >= 3:
                raise ProviderFault("CIRCUIT_OPEN")
            recent = (
                db.scalar(
                    select(func.sum(ProviderMinute.requests)).where(
                        ProviderMinute.provider == provider,
                        ProviderMinute.period >= minute - timedelta(minutes=1),
                    )
                )
                or 0
            )
            if recent + policy.credits_per_call > policy.confirmed_minute_credits * 8 // 10:
                raise ProviderFault("RATE_LIMITED")
            # One SQL snapshot counts settled and in-flight credits consistently across midnight.
            rolling = (
                db.scalar(
                    text("""SELECT
                coalesce((SELECT sum(l.amount) FROM usage_ledger l JOIN budget_accounts a
                    ON a.id=l.account_id WHERE a.unit='credit' AND a.owner_key=:provider
                    AND l.kind='consume' AND l.created_at>=:cutoff),0)
                + coalesce((SELECT sum(e.maximum) FROM dispatch_exposures e
                    JOIN usage_dispatches d ON d.id=e.dispatch_id
                    JOIN budget_accounts a ON a.id=e.account_id
                    WHERE a.unit='credit' AND a.owner_key=:provider AND d.state='dispatched'),0)
                """),
                    {"provider": provider, "cutoff": datetime.now(UTC) - timedelta(hours=24)},
                )
                or 0
            )
            if rolling + policy.credits_per_call > policy.confirmed_daily_credits * 8 // 10:
                raise ProviderFault("RATE_LIMITED")
            usage.requests += policy.credits_per_call
            amounts = {}
            money_accounts = 0
            credit_account = False
            request_account = False
            for account, _allocation in db.execute(
                select(BudgetAccount, Allocation)
                .join(Allocation, BudgetAccount.id == Allocation.account_id)
                .where(Allocation.reservation_id == run.reservation_id)
            ):
                if account.unit == "usd_micro" and policy.maximum_cost_micro:
                    amounts[account.id] = policy.maximum_cost_micro
                    money_accounts += 1
                elif account.unit == "credit" and account.owner_key == provider:
                    amounts[account.id] = policy.credits_per_call
                    credit_account = True
                elif account.unit == "request":
                    amounts[account.id] = 1
                    request_account = True
            if (
                not credit_account
                or not request_account
                or (policy.maximum_cost_micro and money_accounts != 3)
            ):
                raise ProviderFault("BUDGET_DENIED")
            try:
                dispatch = self.budgets.dispatch(
                    run.reservation_id, logical_key, amounts, session=db
                )
            except (BudgetError, Conflict) as exc:
                raise ProviderFault("BUDGET_DENIED") from exc
            # A recorded dispatch is never sent again, even if its earlier response is unknown.
            row = db.get(Dispatch, dispatch)
            assert row
            if row.state != "dispatched":
                raise ProviderFault("REPLAY_DENIED")
            remaining = (run.deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                raise ProviderFault("TIMEOUT")
        span.set(dispatch_recorded=True, reserved_cost_micro=policy.maximum_cost_micro)
        if model_usage:
            model_usage.dispatch_recorded = True
        headers = {"Accept-Encoding": "identity"}
        query = dict(params or {})
        if provider in {"mistral", "tavily"}:
            headers["Authorization"] = f"Bearer {key}"
        elif provider == "ors":
            headers["Authorization"] = str(key)
        elif provider == "gemini":
            headers["x-goog-api-key"] = str(key)
        elif provider == "tfl":
            query["app_key"] = str(key)  # TfL accepts the key only as a query parameter.
        elif provider == "brave":
            headers["X-Subscription-Token"] = str(key)
        else:
            query["apiKey"] = key
        actuals = None
        cost: int | None = None
        try:
            guard.check()
            # Admission/locking time does not extend the original run deadline.
            remaining = min(remaining, (run.deadline - datetime.now(UTC)).total_seconds())
            if remaining <= 0:
                raise ProviderFault("TIMEOUT")
            read_limit = READ_TIMEOUT_S.get(provider, 8)
            deadline = time.monotonic() + min(remaining, read_limit + 4)
            span.set(http_attempted=True)
            if model_usage:
                model_usage.http_attempted = True
            with self.client.stream(
                "POST" if body is not None else "GET",
                url,
                params=query,
                headers=headers,
                json=body,
                timeout=httpx.Timeout(
                    min(read_limit, remaining), connect=min(CONNECT_TIMEOUT_S, remaining)
                ),
            ) as response:
                if response.status_code == 429:
                    raise ProviderFault("RATE_LIMITED")
                # Tavily reports exhausted plan/pay-as-you-go allowances as 432/433.
                if response.status_code in {401, 403, 432, 433}:
                    raise ProviderFault("PROVIDER_DENIED")
                if response.status_code >= 400:
                    raise ProviderFault("PROVIDER_UNAVAILABLE")
                if response.is_redirect:
                    raise ProviderFault("REDIRECT_DENIED")
                if "json" not in response.headers.get("content-type", ""):
                    raise ProviderFault("BAD_PROVIDER_RESPONSE")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderFault("ENCODING_UNSUPPORTED")
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    guard.check()
                    if time.monotonic() > deadline:
                        raise ProviderFault("TIMEOUT")
                    data.extend(chunk)
                    if len(data) > 1000000:
                        raise ProviderFault("RESPONSE_TOO_LARGE")
                payload = json.loads(data)
                guard.check()
                if not isinstance(payload, dict):
                    raise ProviderFault("BAD_PROVIDER_RESPONSE")
                cost = (
                    actual_model_cost(payload) if actual_model_cost else policy.maximum_cost_micro
                )
                if cost is not None and not 0 <= cost <= policy.maximum_cost_micro:
                    raise ProviderFault("ACCOUNTING_ANOMALY")
                if cost is not None:
                    with self.sessions() as db:
                        accounts = {
                            a.id: a
                            for a in db.scalars(
                                select(BudgetAccount).where(BudgetAccount.id.in_(amounts))
                            )
                        }
                    actuals = {
                        aid: (cost if accounts[aid].unit == "usd_micro" else value)
                        for aid, value in amounts.items()
                    }
                return payload
        except httpx.TimeoutException as exc:
            raise ProviderFault("TIMEOUT") from exc
        except ProviderFault as exc:
            if exc.code in {"ACCOUNTING_ANOMALY", "PROVIDER_DENIED", "RATE_LIMITED"}:
                with self.sessions.begin() as db:
                    control = db.get(RuntimeControl, "live_enabled")
                    if control:
                        control.enabled = False
                        control.description = (
                            f"Paused after {provider} {exc.code}; operator review required"
                        )
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderFault("BAD_PROVIDER_RESPONSE") from exc
        finally:
            with self.telemetry.span(
                "budget.settle",
                accounting_status=("usage_priced" if actual_model_cost else "policy_priced")
                if actuals is not None
                else "maximum_exposure",
                reserved_cost_micro=policy.maximum_cost_micro,
                settled_cost_micro=cost if actuals is not None else policy.maximum_cost_micro,
            ):
                self.budgets.settle_dispatch(dispatch, actuals)
            if actuals is None:
                with self.sessions.begin() as db:
                    db.execute(
                        update(ProviderMinute)
                        .where(ProviderMinute.provider == provider, ProviderMinute.period == minute)
                        .values(failures=ProviderMinute.failures + 1)
                    )
