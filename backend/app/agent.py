"""One bounded LangGraph agent, owned run lifecycle and durable admission/accounting."""

import hashlib
import hmac
import ipaddress
import json
import logging
import re
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.action_policy import action_key
from app.agent_contracts import (
    ActiveItinerary,
    Envelope,
    FinishChoice,
    MutationIntent,
    ToolChoice,
    TurnInput,
)
from app.agent_model import MistralActions
from app.agent_models import AgentRun, Conversation, Message, RunEvent, ToolExecution
from app.agent_policy import CALL_CAPS, ProviderSettings
from app.agent_tools import CAPS, Tools
from app.budgets import BudgetError, Budgets, fingerprint
from app.checkpoints import saver
from app.config import Settings
from app.db import create_database
from app.execution import ExecutionTimeout
from app.gemini_model import GeminiActions
from app.itinerary_chat import EDIT_REFERENCE, ChatEdit, parse_edit, target_visit
from app.model_usage import ModelUsage, summarize_usage
from app.models import BudgetAccount, Destination, Principal, RuntimeControl
from app.mutation_reviews import MutationReviews
from app.planning import EVENING_OUTDOOR
from app.planning_contracts import MAX_PLAN_CANDIDATES, EditRequest, GenerateRequest, Snapshot
from app.planning_models import PlanProposal
from app.planning_service import PlanError, PlanningService
from app.planning_time import instant
from app.provider_http import PaidHTTP, ProviderFault
from app.refinement import (
    THIN_RADIUS_M,
    area_groups,
    balance_groups,
    distinct,
    evening_group,
    regenerate_choice,
    route_choices,
    settle_groups,
    usual_minutes,
)
from app.search import SearchService
from app.telemetry import observed
from app.trip_pipeline import (
    INDOOR_UNTIL,
    TripPipeline,
    careful_pace,
    daily_hours,
    day_stops,
    generic_interest,
    runs_into_evening,
)
from app.turnstile import Turnstile, TurnstileError

log = logging.getLogger(__name__)
TERMINAL = {"completed", "partial", "failed", "cancelled", "interrupted"}
ADMISSION_LOCK = 44002510
WORKER_LOCK = 44002511


# Conservative per-run input bound: bytes are counted as tokens. Gemini declares
# every tool schema in each call (~14,000-byte bound vs ~3,000 reported tokens),
# so its run bound allows the documented four decisions at its 32,000 per-call cap.
# Money is limited separately by per-call reservations and the $0.10 run cap.
# Mistral: three decisions at its 16,000-byte per-call allowance (agent_model.py).
RUN_INPUT_BOUND = {"mistral": 48000, "gemini": 128000}


class AgentError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code
        super().__init__(code)


class State(TypedDict):
    steps: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    next: dict[str, Any] | None
    receipts: list[str]
    finish: dict[str, Any] | None
    stop: str | None
    # Server-chosen follow-up actions after a usable itinerary (see refinement.py).
    queue: list[dict[str, Any]]
    near: dict[str, Any] | None
    phase: str | None
    plan_index: int | None
    # Understand -> select -> narrate pipeline for live trip requests (trip_pipeline.py).
    trip_stage: str | None
    trip: dict[str, Any] | None
    pending_finish: dict[str, Any] | None


def plan_has_visits(choice: ToolChoice, result: Envelope) -> bool:
    """A newly generated (not edited) itinerary that schedules at least one visit."""
    if choice.tool != "generate_or_optimize_itinerary" or choice.arguments.get("action") == "edit":
        return False
    data = result.data if isinstance(result.data, dict) else {}
    raw_days = data.get("days")
    days: list[Any] = raw_days if isinstance(raw_days, list) else []
    return result.status in {"ok", "partial"} and any(
        isinstance(item, dict) and item.get("kind") == "visit"
        for day in days
        if isinstance(day, dict)
        for item in (day.get("items") or [])
    )


class RunGuard:
    def __init__(self, service: "AgentService", run_id: uuid.UUID, live: bool):
        self.service, self.run_id, self.live = service, run_id, live
        self.external_count = 0
        self.tool_counts: dict[str, int] = {}
        self.model_usage: list[ModelUsage] = []
        with service.sessions() as db:
            run = db.get(AgentRun, run_id)
            seconds = (run.deadline - datetime.now(UTC)).total_seconds() if run else 0
        self.until = time.monotonic() + max(0, seconds)

    def check(self) -> None:
        with self.service.sessions() as db:
            run = db.get(AgentRun, self.run_id)
            owner = db.get(Principal, run.principal_id) if run else None
            if (
                not run
                or run.status in TERMINAL
                or run.cancel_requested
                or not owner
                or owner.revoked_at
            ):
                raise ProviderFault("CANCELLED")
            if (
                time.monotonic() >= self.until
                or run.deadline <= datetime.now(UTC)
                or owner.expires_at <= datetime.now(UTC)
            ):
                raise ProviderFault("TIMEOUT")
            if self.live:
                control = db.get(RuntimeControl, "live_enabled")
                if not control or not control.enabled or not self.service.settings.allow_live:
                    raise ProviderFault("LIVE_DISABLED")

    def lock_write(self, db: Session) -> None:
        """Serialize final mutation authority with the cancellation endpoint."""
        self.check()
        run = db.scalar(select(AgentRun).where(AgentRun.id == self.run_id).with_for_update())
        if not run or run.cancel_requested or run.status in TERMINAL:
            raise ProviderFault("CANCELLED")
        if time.monotonic() >= self.until or run.deadline <= datetime.now(UTC):
            raise ProviderFault("TIMEOUT")


class AgentService:
    def __init__(self, settings: Settings, search: SearchService):
        self.settings = settings
        self.telemetry = search.telemetry
        self.engine, self.sessions = create_database(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
        )
        self.turnstile = Turnstile(settings)
        self.trip = TripPipeline(self)
        self.budgets = Budgets(self.sessions)
        self.providers = ProviderSettings(settings)
        self.http = PaidHTTP(self.sessions, self.providers, telemetry=self.telemetry)
        self.tools = Tools(search, self.http)
        self.model = (
            GeminiActions(self.http)
            if settings.llm_provider == "gemini"
            else MistralActions(self.http)
        )
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cultural-agent")
        self.worker_connection: Any = None
        self.running = False

    def start(self) -> None:
        if self.running:
            return
        try:
            connection = self.engine.connect()
            acquired = connection.scalar(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": WORKER_LOCK}
            )
            connection.commit()
            if not acquired:
                connection.close()
                return
            self.worker_connection = connection
            self.recover()
            self.running = True
        except Exception:
            log.warning("Agent worker unavailable; local search remains available")
            if self.worker_connection:
                self.worker_connection.close()
                self.worker_connection = None

    def close(self) -> None:
        # Cooperative cancellation is checked between nodes and within bounded HTTP reads.
        if self.running:
            with self.sessions.begin() as db:
                db.execute(
                    update(AgentRun)
                    .where(AgentRun.status.in_(["queued", "running"]))
                    .values(cancel_requested=True)
                )
        self.executor.shutdown(wait=True, cancel_futures=False)
        if self.running:
            self.recover()
        if self.worker_connection:
            self.worker_connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": WORKER_LOCK}
            )
            self.worker_connection.close()
            self.worker_connection = None
        self.turnstile.close()
        self.http.client.close()
        self.engine.dispose()
        self.running = False

    def network(self, address: str) -> str:
        try:
            ip = ipaddress.ip_address(address)
            prefix = str(
                ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 56}", strict=False)
            )
        except ValueError:
            prefix = "unknown"
        week = int(datetime.now(UTC).timestamp()) // 604800
        return hmac.new(
            self.settings.session_secret.get_secret_value().encode(),
            f"{week}:{prefix}".encode(),
            hashlib.sha256,
        ).hexdigest()

    def local_override(self) -> bool:
        return self.settings.local_live_turns is not None and self.settings.app_env == "development"

    def live_turn_limit(self, owner: Any) -> int:
        if owner.kind == "invite":
            return 20
        if self.local_override():
            assert self.settings.local_live_turns is not None
            return self.settings.local_live_turns
        return 3

    def live_enabled(self) -> bool:
        with self.sessions() as db:
            control = db.get(RuntimeControl, "live_enabled")
            return bool(
                self.running
                and self.settings.allow_live
                and self.turnstile.ready
                and control
                and control.enabled
            )

    @staticmethod
    def owned(db: Any, model: Any, identifier: uuid.UUID, owner: uuid.UUID) -> Any:
        row = db.scalar(select(model).where(model.id == identifier, model.principal_id == owner))
        if row is None:
            raise AgentError(404, "NOT_FOUND")
        return row

    def account(
        self, db: Any, scope: str, owner: str, start: datetime, end: datetime, unit: str, cap: int
    ) -> uuid.UUID:
        db.execute(
            insert(BudgetAccount)
            .values(
                id=uuid.uuid4(),
                scope=scope,
                owner_key=owner,
                period_start=start,
                period_end=end,
                unit=unit,
                cap=cap,
                spent=0,
                reserved=0,
            )
            .on_conflict_do_nothing()
        )
        account = db.scalar(
            select(BudgetAccount).where(
                BudgetAccount.scope == scope,
                BudgetAccount.owner_key == owner,
                BudgetAccount.period_start == start,
                BudgetAccount.unit == unit,
            )
        )
        assert account
        if account.cap != cap:
            raise AgentError(503, "BUDGET_CAP_CHANGE_REQUIRES_REVIEW")
        return cast(uuid.UUID, account.id)

    def reserve(self, db: Any, owner: Principal, key: str, deadline: datetime) -> uuid.UUID:
        enabled = self.providers.enabled()
        if not enabled:
            raise AgentError(503, "UNSUPPORTED")
        now = datetime.now(UTC)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        month_end = (
            month.replace(year=month.year + 1, month=1)
            if month.month == 12
            else month.replace(month=month.month + 1)
        )
        maximum = sum(p.maximum_cost_micro * CALL_CAPS[name] for name, p in enabled.items())
        if maximum > 100000:
            raise AgentError(503, "PRICE_ENVELOPE_EXCEEDS_RUN_CAP")
        amounts = {}
        if maximum:
            for scope, who, start, end, cap in (
                (
                    "global_day",
                    "global",
                    day,
                    day + timedelta(days=1),
                    self.settings.local_daily_budget_micro or 1000000,
                ),
                ("global_month", "global", month, month_end, 10000000),
                (
                    "principal_day",
                    str(owner.id),
                    day,
                    day + timedelta(days=1),
                    2000000 if owner.kind == "invite" or self.local_override() else 300000,
                ),
            ):
                amounts[self.account(db, scope, who, start, end, "usd_micro", cap)] = maximum
        for name, p in enabled.items():
            amounts[
                self.account(
                    db,
                    "provider_day",
                    name,
                    day,
                    day + timedelta(days=1),
                    "credit",
                    p.confirmed_daily_credits * 8 // 10,
                )
            ] = p.credits_per_call * CALL_CAPS[name]
        amounts[
            self.account(
                db,
                "provider_day",
                "all_http",
                day,
                day + timedelta(days=1),
                "request",
                self.settings.local_daily_requests or 2000,
            )
        ] = 20
        pricing = fingerprint({name: p.model_dump(mode="json") for name, p in enabled.items()})
        try:
            return self.budgets.reserve(
                owner.id, "run:" + key, amounts, pricing, deadline, session=db
            )
        except BudgetError as exc:
            raise AgentError(429, "BUDGET_DENIED") from exc

    @observed("agent.admit")
    def admit(
        self,
        owner_id: uuid.UUID,
        conversation_id: uuid.UUID,
        key: str,
        payload: TurnInput,
        address: str,
        *,
        turnstile_token: str | None = None,
    ) -> tuple[uuid.UUID, bool]:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", key):
            raise AgentError(422, "INVALID_IDEMPOTENCY_KEY")
        turn = payload.model_dump(mode="json")
        if payload.active_itinerary is None:
            # Preserve idempotency for requests admitted before the optional context existed.
            turn.pop("active_itinerary", None)
        digest = fingerprint({"conversation": str(conversation_id), "turn": turn})
        network = self.network(address)
        if payload.mode == "live":
            # Cheap ownership/replay checks first. Never hold the global admission
            # lock or a DB transaction open during external verification.
            with self.sessions() as db:
                self.owned(db, Conversation, conversation_id, owner_id)
                owner = db.get(Principal, owner_id)
                if not owner or owner.revoked_at or owner.expires_at <= datetime.now(UTC):
                    raise AgentError(401, "UNAUTHENTICATED")
                existing = db.scalar(
                    select(AgentRun).where(
                        AgentRun.principal_id == owner_id, AgentRun.request_key == key
                    )
                )
                if existing:
                    if existing.request_hash != digest:
                        raise AgentError(409, "IDEMPOTENCY_CONFLICT")
                    return existing.id, False
                control = db.get(RuntimeControl, "live_enabled")
                if not self.settings.allow_live or not control or not control.enabled:
                    raise AgentError(503, "LIVE_DISABLED")
            try:
                self.turnstile.verify(turnstile_token, network)
            except TurnstileError as exc:
                raise AgentError(exc.status, exc.code) from None
        with self.sessions.begin() as db:
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": ADMISSION_LOCK})
            self.owned(db, Conversation, conversation_id, owner_id)
            existing = db.scalar(
                select(AgentRun).where(
                    AgentRun.principal_id == owner_id, AgentRun.request_key == key
                )
            )
            if existing:
                if existing.request_hash != digest:
                    raise AgentError(409, "IDEMPOTENCY_CONFLICT")
                return existing.id, False
            if not self.running:
                raise AgentError(503, "WORKER_UNAVAILABLE")
            now = datetime.now(UTC)
            owner = db.get(Principal, owner_id)
            if not owner or owner.revoked_at or owner.expires_at <= now:
                raise AgentError(401, "UNAUTHENTICATED")
            active = list(
                db.scalars(select(AgentRun).where(AgentRun.status.in_(["queued", "running"])))
            )
            if len(active) >= 2 or any(
                r.principal_id == owner_id or r.network_key == network for r in active
            ):
                raise AgentError(429, "CONCURRENCY_LIMIT")
            minute = now - timedelta(minutes=1)
            recent = list(db.scalars(select(AgentRun).where(AgentRun.created_at >= minute)))
            if (
                sum(r.principal_id == owner_id for r in recent) >= 30
                or sum(r.network_key == network for r in recent) >= 60
            ):
                raise AgentError(429, "RATE_LIMITED")
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            day_owner = (
                db.scalar(
                    select(func.count())
                    .select_from(AgentRun)
                    .where(AgentRun.principal_id == owner_id, AgentRun.created_at >= day)
                )
                or 0
            )
            day_network = (
                db.scalar(
                    select(func.count())
                    .select_from(AgentRun)
                    .where(AgentRun.network_key == network, AgentRun.created_at >= day)
                )
                or 0
            )
            if day_owner >= (500 if owner.kind == "invite" else 100) or day_network >= 300:
                raise AgentError(429, "DAILY_RUN_LIMIT")
            deadline = now + timedelta(seconds=90)
            reservation = None
            if payload.mode == "live":
                control = db.scalar(
                    select(RuntimeControl)
                    .where(RuntimeControl.name == "live_enabled")
                    .with_for_update()
                )
                if not self.settings.allow_live or not control or not control.enabled:
                    raise AgentError(503, "LIVE_DISABLED")
                if payload.task == "auto" and not self.providers.available(
                    self.settings.llm_provider
                ):
                    raise AgentError(503, "UNSUPPORTED")
                used = (
                    db.scalar(
                        select(func.count())
                        .select_from(AgentRun)
                        .where(
                            AgentRun.principal_id == owner_id,
                            AgentRun.mode == "live",
                            AgentRun.created_at
                            >= now.replace(hour=0, minute=0, second=0, microsecond=0),
                        )
                    )
                    or 0
                )
                if used >= self.live_turn_limit(owner) or (
                    not self.local_override()
                    and any(r.principal_id == owner_id and r.mode == "live" for r in recent)
                ):
                    raise AgentError(429, "LIVE_TURN_LIMIT")
                reservation = self.reserve(db, owner, key, deadline)
            run = AgentRun(
                conversation_id=conversation_id,
                principal_id=owner_id,
                network_key=network,
                request_key=key,
                request_hash=digest,
                request=payload.model_dump(mode="json"),
                mode=payload.mode,
                deadline=deadline,
                reservation_id=reservation,
            )
            db.add(run)
            db.flush()
            db.add(
                Message(
                    conversation_id=conversation_id,
                    run_id=run.id,
                    role="user",
                    text=payload.message,
                )
            )
            db.add(RunEvent(run_id=run.id, sequence=1, kind="queued", data={}))
            return run.id, True

    def launch(self, run_id: uuid.UUID) -> None:
        context = copy_context()
        self.executor.submit(context.run, self.execute, run_id)

    def event(self, run_id: uuid.UUID, kind: str, data: dict[str, Any]) -> None:
        with self.sessions.begin() as db:
            db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            self.event_in(db, run_id, kind, data)

    @staticmethod
    def event_in(db: Any, run_id: uuid.UUID, kind: str, data: dict[str, Any]) -> None:
        number = (
            db.scalar(select(func.max(RunEvent.sequence)).where(RunEvent.run_id == run_id)) or 0
        ) + 1
        db.add(RunEvent(run_id=run_id, sequence=number, kind=kind, data=data))

    def recover(self) -> int:
        with self.sessions() as db:
            interrupted = list(
                db.scalars(select(AgentRun).where(AgentRun.status.in_(["queued", "running"])))
            )
        for run in interrupted:
            if run.reservation_id:
                self.budgets.finish(run.reservation_id)
            with self.sessions.begin() as db:
                row = db.get(AgentRun, run.id)
                assert row
                row.status = "interrupted"
                row.finished_at = datetime.now(UTC)
                row.result = {
                    "status": "partial",
                    "code": "PROCESS_RESTART",
                    "warnings": ["The interrupted run was not replayed."],
                }
                self.event_in(db, run.id, "interrupted", {"code": "PROCESS_RESTART"})
        self.budgets.reconcile_expired()
        return len(interrupted)

    def messages(self, run: AgentRun) -> list[dict[str, str]]:
        with self.sessions() as db:
            messages = list(
                db.scalars(
                    select(Message)
                    .where(Message.conversation_id == run.conversation_id)
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(10)
                )
            )
            return [{"role": m.role, "content": m.text} for m in reversed(messages)]

    def trip_enabled(self) -> bool:
        return self.settings.llm_provider == "gemini" and hasattr(self.model, "structured")

    def record(
        self,
        run_id: uuid.UUID,
        index: int,
        tool: str,
        data: dict[str, Any],
        status: Literal["ok", "partial", "error", "unsupported"] = "ok",
    ) -> str:
        """Persist a server-side pipeline step as an ordinary run receipt."""
        key = f"tool:{index}"
        envelope = Envelope(status=status, mode="live", data=data)
        with self.sessions.begin() as db:
            db.add(
                ToolExecution(
                    run_id=run_id,
                    logical_key=key,
                    tool=tool,
                    request_hash=fingerprint({"tool": tool, "index": index}),
                    action_key=fingerprint({"tool": tool, "index": index, "run": str(run_id)}),
                    result=envelope.model_dump(mode="json"),
                )
            )
        self.event(run_id, "tool_completed", {"tool": tool, "status": status, "code": None})
        return key

    def review_chat_edit(
        self, run: AgentRun, guard: "RunGuard", state: State, edit: ChatEdit | None
    ) -> dict[str, Any]:
        index = len(state["receipts"])
        tool = "trip_planning_blocked"
        data: dict[str, Any]
        summary = "Use the saved itinerary to choose one visit to remove, replace, lock or move."
        if edit and run.request.get("active_itinerary"):
            context = ActiveItinerary.model_validate(run.request["active_itinerary"])
            planning = PlanningService(self.tools.search)
            try:
                trip = planning.load(run.principal_id, context.id)
                if trip.revision != context.revision:
                    raise PlanError(409, "REVISION_CONFLICT")
                target = target_visit(trip, edit.target)
                if target is None:
                    summary = "Name exactly one visit as it appears in your saved itinerary."
                else:
                    day, item = target
                    order: list[uuid.UUID] = []
                    replacement = None
                    if edit.replacement:
                        names = self.trip.named_places(
                            [edit.replacement], trip.snapshot.constraints.destination_id
                        )
                        resolved = names.get(edit.replacement)
                        if not resolved:
                            raise PlanError(404, "REPLACEMENT_NOT_FOUND")
                        replacement = uuid.UUID(resolved)
                    if edit.action == "reorder":
                        order = [visit.id for visit in day.items if visit.kind == "visit"]
                        position = order.index(item.id)
                        destination = position + edit.direction
                        if not 0 <= destination < len(order):
                            raise PlanError(409, "VISIT_AT_DAY_EDGE")
                        order[position], order[destination] = order[destination], order[position]
                    command = EditRequest(
                        base_revision=context.revision,
                        action=edit.action,
                        day_id=day.id,
                        item_id=item.id if edit.action != "reorder" else None,
                        replacement_place_id=replacement,
                        ordered_item_ids=order,
                        reason="Requested in the itinerary conversation",
                    )
                    review = MutationReviews(planning).prepare(
                        run.principal_id,
                        MutationIntent(
                            tool="generate_or_optimize_itinerary",
                            arguments={
                                "action": "edit",
                                "itinerary_id": str(context.id),
                                "edit": command.model_dump(mode="json"),
                            },
                        ),
                        run_id=run.id,
                        check=guard.check,
                    )
                    tool = "trip_edit_review"
                    data = {"review_id": str(review.id)}
            except PlanError as exc:
                summary = {
                    "REVISION_CONFLICT": "Reload the latest itinerary revision before editing.",
                    "REPLACEMENT_NOT_FOUND": "I couldn't match the replacement to the catalogue.",
                    "VISIT_AT_DAY_EDGE": "The visit is already at that end of the day.",
                }.get(
                    exc.code,
                    "This change couldn't be prepared. Check the saved plan and its constraints.",
                )
        if tool == "trip_planning_blocked":
            data = {"planning_block": {"status": "needs_clarification", "detail": summary}}
        key = self.record(run.id, index, tool, data)
        return {
            "trip_stage": "done",
            "receipts": [*state["receipts"], key],
            "finish": {"result_indices": [index]},
        }

    def trip_start(self, run: AgentRun, guard: "RunGuard", state: State) -> dict[str, Any]:
        from app.trip_contracts import Need

        london = self.trip.london()
        if london is None:
            return {"trip_stage": "loop"}
        counted: dict[str, Any] = {"llm_calls": state["llm_calls"] + 1, "steps": state["steps"] + 1}
        try:
            request, usage = self.trip.understand(guard, self.messages(run), state)
        except ProviderFault as exc:
            return counted | {"stop": exc.code, "next": None, "trip_stage": "failed"}
        counted["input_tokens"] = state["input_tokens"] + usage["input_tokens"]
        counted["output_tokens"] = state["output_tokens"] + usage["output_tokens"]
        consent = bool(run.request.get("allow_estimated_walking"))
        initial_constraints, needs = self.trip.constraints(request, london, consent, {})
        block = (
            self.trip.planning_block(request, initial_constraints, needs)
            if request.intent == "plan"
            else None
        )
        understood = len(state["receipts"])
        receipts = [
            *state["receipts"],
            self.record(
                run.id,
                understood,
                "understand_trip",
                {
                    "request": request.model_dump(mode="json"),
                    "needs": [n.model_dump() for n in needs],
                    **(
                        {"planning_block": {"status": block[0], "detail": block[1]}}
                        if block
                        else {}
                    ),
                },
            ),
        ]
        counted["receipts"] = receipts
        if request.intent == "question":
            return counted | {"trip_stage": "loop"}
        if request.intent == "out_of_scope" or block:
            return counted | {"trip_stage": "done", "finish": {"result_indices": [understood]}}
        candidates, must_see = self.trip.retrieve(request, london)
        visited = self.trip.visited(request, london)
        avoided = self.trip.avoided(request, london)
        bounds = self.trip.bounds(request)
        seen = frozenset(i for i in [*visited.values(), *avoided.values()] if i)
        pinned = {i for i in must_see.values() if i}
        by_id = {c["id"]: c for c in candidates}
        missing = [name for name, identifier in must_see.items() if identifier is None]
        conflicting = [
            name
            for name, identifier in must_see.items()
            if identifier
            and (
                identifier in seen
                or (identifier in by_id and not bounds.allows_entry(by_id[identifier]))
            )
        ]
        if conflicting or missing:
            reasons = []
            alternatives: list[str] = []
            if conflicting:
                reasons.append(
                    "These required stops conflict with your exclusions or travel area: "
                    + ", ".join(conflicting)
                    + ". Choose which requirement to keep."
                )
            if missing:
                reasons.append(
                    "These required stops could not be matched within your catalogue filters: "
                    + ", ".join(missing)
                    + "."
                )
                alternatives = self.trip.substitutes(
                    request, london, bounds, candidates, seen | pinned
                )
                if alternatives:
                    reasons.append(
                        "Catalogue alternatives to consider: "
                        + "; ".join(alternatives)
                        + ". Tell me which substitute to use. Entry and travel still need checking."
                    )
                else:
                    reasons.append("Check the place name or tell me what you would accept instead.")
            index = len(receipts)
            receipts.append(
                self.record(
                    run.id,
                    index,
                    "trip_planning_blocked",
                    {
                        "planning_block": {
                            "status": "needs_clarification",
                            "detail": " ".join(reasons),
                            **({"alternatives": alternatives} if alternatives else {}),
                        }
                    },
                )
            )
            return counted | {
                "trip_stage": "done",
                "finish": {"result_indices": [understood, index]},
            }
        candidates = [c for c in candidates if c["id"] not in seen and bounds.allows_entry(c)]
        if bounds.narrowing:
            # The interest search ranks all of London; a trip confined to an area or to
            # a base's reach also gets the well-known places there (scenario runs: a
            # Croydon stay was planned in Kew, 18 km away).
            known = {c["id"] for c in candidates} | seen
            for centre, radius in bounds.search_centres():
                for spare in self.trip.spares(
                    london,
                    [centre],
                    known,
                    list(request.avoid_categories),
                    per_centre=12,
                    radius=radius,
                    within=bounds,
                ):
                    candidates.append(spare)
                    known.add(spare["id"])
        disliked = self.trip.clashing(
            [c for c in candidates if c["id"] not in pinned], request.avoid_themes
        )
        candidates = [c for c in candidates if c["id"] not in disliked]
        self.trip.relate(candidates, request.interests)
        if not candidates:
            return counted | {"trip_stage": "done", "finish": {"result_indices": [understood]}}
        running = {**state, **counted}
        counted["llm_calls"] += 1
        counted["steps"] += 1
        try:
            picks, unverified, usage = self.trip.propose(
                guard,
                request,
                candidates,
                must_see,
                london,
                running,
                exclude=seen | disliked,
                within=bounds,
            )
            proposed = len(picks) + len(unverified)
        except ProviderFault as exc:
            return counted | {"stop": exc.code, "next": None, "trip_stage": "failed"}
        counted["input_tokens"] += usage["input_tokens"]
        counted["output_tokens"] += usage["output_tokens"]
        # The model's own choices pass the same checks: no exchanges or private clubs
        # (scenario runs: the Stock Exchange for Jewish heritage), nothing disliked.
        entries = {c["id"]: c for c in candidates}
        optional = [p["id"] for p in picks if p["id"] not in pinned]
        rejected = self.trip.not_stops(optional) | self.trip.clashing(
            [entries[i] for i in optional if i in entries], request.avoid_themes
        )
        if rejected and any(p["id"] not in rejected for p in picks):
            picks = [p for p in picks if p["id"] not in rejected]
        self.trip.relate(candidates, request.interests)
        constraints, needs = self.trip.constraints(
            request, london, consent, must_see, visited, avoided, bounds
        )
        if unverified:
            # The model named places the verified catalogue does not hold: never planned.
            needs.append(
                Need(
                    need="Suggestions not in the verified catalogue",
                    status="not_applied",
                    detail="Not planned because they could not be matched to a verified "
                    "place: " + ", ".join(unverified[:6]) + ".",
                )
            )
        query = " ".join(request.interests)[:240] or "famous landmarks"
        where = {c["id"]: c for c in candidates}
        must_ids = set(constraints["must_see_ids"])
        unique = {
            s["id"] for s in distinct([where[p["id"]] for p in picks if p["id"] in where], must_ids)
        }
        picks = [p for p in picks if p["id"] in unique or p["id"] not in where]
        plan_days = int(constraints["days"])
        supported = {c["id"] for c in candidates if c.get("supported_matches")} | must_ids
        if len(supported & {p["id"] for p in picks}) >= max(2, plan_days * 2):
            # A coherent theme can yield a shorter day without unrelated proposal fillers.
            picks = [p for p in picks if p["id"] in supported]
        # An evening-only arrival day gets its own outdoor stops; areas go to full days.
        arrival_evening = bool(constraints.get("first_day_end")) and plan_days > 1
        groups = area_groups(
            [where[p["id"]] for p in picks if p["id"] in where],
            plan_days - arrival_evening,
            must_ids,
        )
        if groups:
            # Well-known places near each day's centre join the pool, so thin days can
            # be topped up even when the interest search found nothing close by.
            centres = [
                (float(where[g[0]]["latitude"]), float(where[g[0]]["longitude"]))
                for g in groups
                if g
            ]
            avoid = [c for c in request.avoid_categories]
            evening = runs_into_evening(request)
            # Five per day centre: thin days are topped up from these (live: an East End
            # day held one stop because nothing well-known nearby was in the pool).
            spares = self.trip.spares(
                london, centres, set(where) | seen, avoid, per_centre=5, within=bounds
            )
            # Thin days look up to 4 km out; outer districts have little within 2 km
            # (scenario runs: Crystal Palace and Olympic Park days kept one or two stops).
            spares += self.trip.spares(
                london,
                centres,
                set(where) | seen | {s["id"] for s in spares},
                avoid,
                per_centre=3,
                radius=THIN_RADIUS_M,
                within=bounds,
            )
            if evening:
                # After indoor venues close only sights seen from outside can be planned
                # (live: 16:47-18:30 and the time after dinner stayed empty).
                known = set(where) | seen | {s["id"] for s in spares}
                spares += self.trip.spares(
                    london,
                    centres,
                    known,
                    avoid,
                    per_centre=2,
                    categories=EVENING_OUTDOOR,
                    within=bounds,
                )
            unwanted = self.trip.clashing(spares, request.avoid_themes)
            spares = [s for s in spares if s["id"] not in unwanted]
            self.trip.relate(spares, request.interests)
            for spare in spares:
                candidates.append(spare)
                where[spare["id"]] = spare
            # Retrieved places fill days too: those typed as offices, stations or
            # universities are left out unless the model chose them (second live run:
            # the London Stock Exchange and LSE came back from the search pool).
            chosen_ids = {p["id"] for p in picks}
            weak = self.trip.unvisitable([c["id"] for c in candidates if c["id"] not in chosen_ids])
            specific = any(not generic_interest(interest) for interest in request.interests)
            relevant = {c["id"] for c in candidates if c.get("supported_matches")}
            enough_relevant = specific and len(relevant) >= max(2, plan_days * 2)
            pool = [
                c
                for c in candidates
                if c["id"] not in weak
                and (
                    not enough_relevant
                    or c["id"] in relevant
                    or c["id"] in chosen_ids
                    or (evening and c["category"] in EVENING_OUTDOOR)
                )
            ]
            # One spare nearby option per day; the planner keeps it only if time allows
            # (live single-day plans ended early, e.g. straight after the Tower of London).
            stops = day_stops(request)
            per_day = min(
                stops + 1 if careful_pace(request) or specific else max(stops + 1, 9),
                MAX_PLAN_CANDIDATES // plan_days,
            )
            groups = settle_groups(
                groups,
                pool,
                per_day,
                plan_days - arrival_evening,
                must_ids,
                prefer=EVENING_OUTDOOR if evening else frozenset(),
            )
            first, last, _ = daily_hours(request)
            window = (last.hour * 60 + last.minute) - (first.hour * 60 + first.minute)
            after = (last.hour * 60 + last.minute) - (INDOOR_UNTIL.hour * 60)
            groups = balance_groups(
                groups,
                pool,
                per_day,
                EVENING_OUTDOOR,
                # One outdoor sight, plus one per 90 min of evening (at most four).
                min(4, 1 + after // 90) if after > 0 else 0,
                must_ids,
                minutes={p["id"]: p["minutes"] for p in picks if p.get("minutes")},
                # Meals take 45 min each; a dinner joins days past about 19:15.
                # Careful days are not filled to the window: rest and slower transfers.
                capacity=0
                if careful_pace(request)
                else window - 45 * (1 + (last.hour * 60 + last.minute >= 19 * 60 + 15)),
            )
            if arrival_evening:
                groups = [evening_group(pool, groups, EVENING_OUTDOOR), *groups]
            chosen = {p["id"] for p in picks}
            for pid in (i for g in groups for i in g if i not in chosen):
                picks.append(
                    {
                        "id": pid,
                        "name": where[pid]["name"],
                        "reason": "Close to your other stops that day, if time allows.",
                        "image": where[pid].get("image"),
                        **(
                            {"minutes": usual}
                            if (usual := usual_minutes(where[pid])) is not None
                            else {}
                        ),
                    }
                )
            # Picks left out of every area are not offered to the planner either
            # (live: a dropped far park came back into a one-day plan).
            grouped = {i for g in groups for i in g}
            picks = [p for p in picks if p["id"] in grouped or p["id"] not in where]
        optional_ids = [pick["id"] for pick in picks if pick["id"] not in must_ids]
        if len(optional_ids) + len(must_ids) > MAX_PLAN_CANDIDATES:
            kept = must_ids | set(optional_ids[: MAX_PLAN_CANDIDATES - len(must_ids)])
            picks = [pick for pick in picks if pick["id"] in kept]
            groups = [[pid for pid in group if pid in kept] for group in groups]
        if (
            plan_days == 1
            and must_ids
            and (constraints.get("first_day_origin") or constraints.get("last_day_destination"))
        ):
            # A transfer day with required stops spends its route budget on those stops.
            picks = [pick for pick in picks if pick["id"] in must_ids]
        # Recorded after grouping so the receipt shows the stops actually planned.
        for pick in picks:
            matches = where.get(pick["id"], {}).get("supported_matches", [])
            if pick["id"] in must_ids:
                pick["reason"] = "You requested this stop."
            elif matches:
                pick["reason"] = "Catalogue match for " + ", ".join(matches[:2]) + "."
            else:
                pick["reason"] = "A nearby option from the London catalogue."
        selected = len(receipts)
        counted["receipts"] = [
            *receipts,
            self.record(
                run.id,
                selected,
                "select_trip",
                {
                    "picks": picks,
                    "candidates": len(candidates),
                    "day_groups": groups,
                    "unverified": unverified,
                    "proposed": proposed,
                },
            ),
        ]
        create = {
            "constraints": constraints,
            "candidate_ids": [p["id"] for p in picks],
            "query": query,
            "visit_minutes": {p["id"]: p["minutes"] for p in picks if p.get("minutes")},
            **({"day_groups": groups} if len(groups) > 1 else {}),
        }
        choice = {
            "tool": "generate_or_optimize_itinerary",
            "arguments": {"action": "create", "create": create},
        }
        routing: dict[str, Any] = {"next": choice}
        provider = {"walk": "ors", "transit": "tfl"}[constraints["mode"]]
        if (
            provider == "tfl"
            and self.providers.available(provider)
            and constraints["allow_estimated_walking"]
            and plan_days == 1
            and constraints.get("first_day_origin")
            and len(picks) == 1
        ):
            actual = GenerateRequest.model_validate(create)
            c = actual.constraints
            stop = where[picks[0]["id"]]
            start = instant(c.date_from, c.window(c.date_from).start, c.timezone)
            # A long estimated airport transfer can make the draft empty before refinement.
            # Check the inbound connection to the required stop before attempting the layout.
            routing = {
                "next": {
                    "tool": "calculate_routes",
                    "arguments": {
                        "mode": "transit",
                        "points": [
                            constraints["first_day_origin"],
                            {"latitude": stop["latitude"], "longitude": stop["longitude"]},
                        ],
                        "depart_at": start.isoformat(),
                        "step_free": c.accessibility_required,
                    },
                },
                "queue": [{"choice": choice}],
            }
        elif not constraints["allow_estimated_walking"] and self.providers.available(provider):
            actual = GenerateRequest.model_validate(create)
            # An in-memory preview identifies candidate pairs and departure times.
            # Its estimates never enter a proposal or change the user's consent.
            preview = actual.model_copy(
                update={
                    "constraints": actual.constraints.model_copy(
                        update={"allow_estimated_walking": True, "require_verified_walking": False}
                    )
                }
            )
            try:
                snapshot = PlanningService(self.tools.search).solve(preview, check=guard.check)
            except PlanError:
                snapshot = None
            if snapshot is not None:
                candidate_plan = snapshot.model_dump(mode="json")
                routes = route_choices(candidate_plan, routable=True)
                final = regenerate_choice(candidate_plan) if routes else None
                if final:
                    final["arguments"]["create"]["constraints"] = constraints
                    first_route, *remaining = routes
                    routing = {
                        "phase": "prefetched",
                        "next": first_route,
                        "queue": [{"choice": item} for item in [*remaining, final]],
                    }
        return (
            counted
            | routing
            | {
                "trip_stage": "plan",
                "trip": {
                    "request": request.model_dump(mode="json"),
                    "candidates": candidates,
                    "picks": picks,
                    "needs": [n.model_dump() for n in needs],
                    "indices": [understood, selected],
                },
            }
        )

    def trip_finish(self, run: AgentRun, guard: "RunGuard", state: State) -> dict[str, Any]:
        from app.trip_contracts import Need, TripRequest

        trip = state.get("trip") or {}
        pending = list((state.get("pending_finish") or {}).get("result_indices", []))
        indices = [*trip.get("indices", []), *pending]
        done = {"pending_finish": None, "trip_stage": "done"}
        with self.sessions() as db:
            rows = {
                row.logical_key: row
                for row in db.scalars(select(ToolExecution).where(ToolExecution.run_id == run.id))
            }
        snapshot = None
        proposal_id = None
        planning_error = None
        for index in pending:
            row = rows.get(f"tool:{index}")
            if row is not None and row.tool == "generate_or_optimize_itinerary":
                available = self.plan_snapshot(Envelope.model_validate(row.result))
                if available:
                    snapshot = available
                    proposal_id = uuid.UUID(row.result["data"]["proposal_id"])
                else:
                    planning_error = row.result.get("code")
        if snapshot is None and planning_error:
            detail = {
                "PROPOSAL_LIMIT": (
                    "This browser has reached its limit of recent itinerary proposals. "
                    "Try again after an earlier proposal expires."
                ),
                "CANDIDATE_UNAVAILABLE_OR_OUTSIDE_DESTINATION": (
                    "One of the selected places is no longer eligible for planning. "
                    "Try a different stop."
                ),
                "EVIDENCE_LIMIT": (
                    "The planning evidence exceeded the response limit. Try a shorter trip."
                ),
            }.get(
                planning_error,
                "The planner could not build an itinerary for this request. "
                "Try fewer required stops or a wider time window.",
            )
            receipts = [
                *state["receipts"],
                self.record(
                    run.id,
                    len(state["receipts"]),
                    "trip_planning_blocked",
                    {"planning_block": {"status": "needs_clarification", "detail": detail}},
                ),
            ]
            return done | {
                "receipts": receipts,
                "finish": {"result_indices": sorted(set([*indices, len(receipts) - 1]))},
            }
        if snapshot is None or proposal_id is None or not trip:
            return done | {"finish": {"result_indices": sorted(set(indices))}}
        receipts = list(state["receipts"])
        request = TripRequest.model_validate(trip["request"])
        ideas = self.trip.experiences(snapshot, request)
        presentation = [
            {
                "tool": "understand_trip",
                "data": {
                    "request": {"diet": request.diet, "cuisines": request.cuisines},
                    "needs": trip["needs"],
                },
            },
            {"tool": "select_trip", "data": {"picks": trip["picks"]}},
        ]
        if ideas:
            # Optional things to do near each day's stops (travel guide, unchecked).
            receipts.append(
                self.record(run.id, len(receipts), "suggest_experiences", {"ideas": ideas})
            )
            indices.append(len(receipts) - 1)
            presentation.append({"tool": "suggest_experiences", "data": {"ideas": ideas}})
        if state["llm_calls"] >= 4:
            self.store_presentation(run, proposal_id, presentation)
            return done | {"receipts": receipts, "finish": {"result_indices": sorted(set(indices))}}
        try:
            narrative, usage = self.trip.narrate(
                guard,
                request,
                snapshot,
                trip["picks"],
                trip["candidates"],
                [Need.model_validate(n) for n in trip["needs"]],
                state,
            )
        except ProviderFault:
            # The plan stands without an explanation; nothing is invented in its place.
            self.store_presentation(run, proposal_id, presentation)
            return done | {
                "receipts": receipts,
                "llm_calls": state["llm_calls"] + 1,
                "finish": {"result_indices": sorted(set(indices))},
            }
        index = len(receipts)
        key = self.record(run.id, index, "narrate_trip", narrative)
        presentation.append({"tool": "narrate_trip", "data": narrative})
        self.store_presentation(run, proposal_id, presentation)
        return done | {
            "llm_calls": state["llm_calls"] + 1,
            "steps": state["steps"] + 1,
            "input_tokens": state["input_tokens"] + usage["input_tokens"],
            "output_tokens": state["output_tokens"] + usage["output_tokens"],
            "receipts": [*receipts, key],
            "finish": {"result_indices": sorted({*indices, index})},
        }

    def store_presentation(
        self, run: AgentRun, proposal_id: uuid.UUID, presentation: list[dict[str, Any]]
    ) -> None:
        with self.sessions.begin() as db:
            proposal = db.scalar(
                select(PlanProposal)
                .where(
                    PlanProposal.id == proposal_id, PlanProposal.principal_id == run.principal_id
                )
                .with_for_update()
            )
            if proposal:
                snapshot = Snapshot.model_validate(
                    {**proposal.snapshot, "presentation": presentation}
                )
                proposal.snapshot = snapshot.model_dump(mode="json")

    def plan_snapshot(self, result: Envelope) -> dict[str, Any] | None:
        data = result.data if isinstance(result.data, dict) else {}
        try:
            proposal = uuid.UUID(str(data.get("proposal_id")))
        except ValueError:
            return None
        with self.sessions() as db:
            row = db.get(PlanProposal, proposal)
            return dict(row.snapshot) if row else None

    def refine(
        self, state: State, choice: ToolChoice, result: Envelope, index: int
    ) -> dict[str, Any]:
        """Deterministic follow-ups once an auto run has a usable itinerary.

        Models tend to regenerate a usable plan until the decision limit, and they do
        not reliably fetch real legs. The server does that, then finishes.
        """
        phase = state.get("phase")
        if phase == "prefetched" and choice.tool == "generate_or_optimize_itinerary":
            return {"phase": "done", "finish": {"result_indices": [index]}}
        if plan_has_visits(choice, result) and phase in {None, "routes"}:
            snapshot = self.plan_snapshot(result)
            if snapshot is None:
                return {"phase": "done", "finish": {"result_indices": [index]}}
            if phase is None:
                mode = snapshot["constraints"].get("mode")
                provider = {"walk": "ors", "transit": "tfl"}.get(str(mode))
                routes = route_choices(
                    snapshot, bool(provider) and self.providers.available(str(provider))
                )
                regenerate = regenerate_choice(snapshot) if routes else None
                if routes and regenerate:
                    return {
                        "phase": "routes",
                        "plan_index": index,
                        "queue": [{"choice": c} for c in [*routes, regenerate]],
                    }
            return {"phase": "done", "finish": {"result_indices": [index]}}
        if (
            phase == "routes"
            and choice.tool == "generate_or_optimize_itinerary"
            and not state.get("queue")
        ):
            # The regenerated plan was unusable: keep the first one.
            return {"phase": "done", "finish": {"result_indices": [state["plan_index"]]}}
        return {}

    def context(self, run: AgentRun) -> dict[str, Any]:
        """Server facts for the model: never user/tool text, never a permission grant."""
        with self.sessions() as db:
            london = db.scalar(
                select(Destination.id).where(
                    Destination.slug == "q84", Destination.status == "active"
                )
            )
        return {
            "tool": "server_context",
            "status": "ok",
            "today": datetime.now(UTC).date().isoformat(),
            "london_destination_id": str(london) if london else None,
            # Read-only mirror of consent the user gave in the UI; enforcement stays
            # in the tool layer, so stating it here cannot widen permissions.
            "user_consent": {
                "estimated_walking": bool(run.request.get("allow_estimated_walking")),
                "provisional_save": bool(run.request.get("accept_provisional")),
            },
        }

    def observations(self, run_id: uuid.UUID, receipts: list[str]) -> list[dict[str, Any]]:
        result = []
        with self.sessions() as db:
            for key in receipts:
                row = db.scalar(
                    select(ToolExecution).where(
                        ToolExecution.run_id == run_id, ToolExecution.logical_key == key
                    )
                )
                assert row
                data = row.result.get("data")
                limit = 1400
                if row.tool in {
                    "generate_or_optimize_itinerary",
                    "save_itinerary",
                    "load_itinerary",
                }:
                    if isinstance(data, dict):
                        data = {
                            **{
                                k: data[k]
                                for k in (
                                    "proposal_id",
                                    "itinerary_id",
                                    "revision",
                                    "details_url",
                                    "day_index",
                                )
                                if k in data
                            },
                            "status": data.get("report", {}).get("status"),
                            "unknown_codes": data.get("report", {}).get("unknown_codes", []),
                            "days": [
                                {
                                    "id": day["id"],
                                    "items": [
                                        {k: item[k] for k in ("id", "place_id", "name", "locked")}
                                        for item in day.get("items", [])
                                    ],
                                }
                                for day in data.get("days", [])
                            ],
                        }
                        limit = 4000
                result.append(
                    {
                        "tool": row.tool,
                        "status": row.result["status"],
                        "untrusted_data_excerpt": json.dumps(data, ensure_ascii=False)[:limit],
                    }
                )
        return result

    def execute(self, run_id: uuid.UUID) -> None:
        with self.telemetry.bind(run_id=str(run_id)), self.telemetry.span("agent.run") as span:
            self._execute(run_id)
            with self.sessions() as db:
                run = db.get(AgentRun, run_id)
                if run:
                    span.set(status=run.status)
                    if run.result.get("code"):
                        span.set(code=run.result["code"])
                    if run.status in {"failed", "cancelled", "interrupted"} or (
                        run.status == "partial" and run.result.get("code") != "APPROVAL_REQUIRED"
                    ):
                        span.fail(run.result.get("code") or "EXECUTION_FAILED")

    def _execute(self, run_id: uuid.UUID) -> None:
        with self.sessions.begin() as db:
            run = db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if not run or run.status != "queued":
                return
            run.status = "running"
        guard = RunGuard(self, run_id, run.mode == "live")
        self.event(run_id, "running", {})
        state: State = {
            "steps": 0,
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "next": None,
            "receipts": [],
            "finish": None,
            "stop": None,
            "queue": [],
            "near": None,
            "phase": None,
            "plan_index": None,
            "trip_stage": None,
            "trip": None,
            "pending_finish": None,
        }
        progress: State = state.copy()

        def decide(state: State) -> dict[str, Any]:
            progress.update(state)
            if state.get("stop") or state.get("finish"):
                return {"next": None}
            guard.check()
            if state.get("queue"):
                item, *rest = state["queue"]
                return {"next": item["choice"], "near": item.get("near"), "queue": rest}
            if state.get("pending_finish"):
                return self.trip_finish(run, guard, state)
            if state["steps"] >= 12:
                return {"stop": "STEP_LIMIT", "next": None}
            if run.request["task"] != "auto":
                return (
                    {
                        "steps": state["steps"] + 1,
                        "next": {
                            "tool": run.request["task"],
                            "arguments": run.request["arguments"],
                        },
                    }
                    if not state["receipts"]
                    else {"next": None, "finish": {"result_indices": [0]}}
                )
            if state.get("trip_stage") is None and (
                guard.live or run.request.get("active_itinerary")
            ):
                message = run.request["message"]
                edit = parse_edit(message)
                context = run.request.get("active_itinerary")
                if (context and (edit or not guard.live)) or EDIT_REFERENCE.search(message):
                    return self.review_chat_edit(run, guard, state, edit)
            if not guard.live:
                return {"stop": "LIVE_MODEL_REQUIRED", "next": None}
            if state["llm_calls"] >= 4:
                return {"stop": "LLM_LIMIT", "next": None}
            carry: dict[str, Any] = {}
            if state.get("trip_stage") is None and self.trip_enabled():
                carry = self.trip_start(run, guard, state)
                if carry.get("trip_stage") != "loop" or carry.get("stop"):
                    return carry
                # A question: keep the recorded understanding and continue in the loop.
                state = cast(State, {**state, **carry})
                if state["llm_calls"] >= 4:
                    return carry | {"stop": "LLM_LIMIT", "next": None}
            try:
                choice, input_tokens, output_tokens = self.model.choose(
                    guard,
                    self.messages(run),
                    [self.context(run), *self.observations(run_id, state["receipts"])],
                    RUN_INPUT_BOUND[self.settings.llm_provider] - state["input_tokens"],
                    6000 - state["output_tokens"],
                )
            except ProviderFault as exc:
                return carry | {
                    "stop": exc.code,
                    "next": None,
                    "llm_calls": state["llm_calls"] + 1,
                }
            changes = carry | {
                "steps": state["steps"] + 1,
                "llm_calls": state["llm_calls"] + 1,
                "input_tokens": state["input_tokens"] + input_tokens,
                "output_tokens": state["output_tokens"] + output_tokens,
            }
            if isinstance(choice, FinishChoice):
                return changes | {"finish": choice.model_dump(mode="json"), "next": None}
            return changes | {"next": choice.model_dump(mode="json")}

        def execute_tool(state: State) -> dict[str, Any]:
            progress.update(state)
            guard.check()
            if state["steps"] >= 12 or len(state["receipts"]) >= 12:
                return {"stop": "STEP_LIMIT", "next": None}
            choice = ToolChoice.model_validate(state["next"])
            key = f"tool:{len(state['receipts'])}"
            request_hash = fingerprint(choice.model_dump(mode="json"))
            semantic_key = action_key(choice)
            with self.sessions() as db:
                previous = db.scalar(
                    select(ToolExecution).where(
                        ToolExecution.run_id == run_id, ToolExecution.logical_key == key
                    )
                )
            if previous:
                if previous.request_hash != request_hash:
                    raise ProviderFault("REPLAY_CONFLICT")
                result = Envelope.model_validate(previous.result)
            else:
                with self.sessions() as db:
                    repeated = db.scalar(
                        select(ToolExecution.id).where(
                            ToolExecution.run_id == run_id, ToolExecution.action_key == semantic_key
                        )
                    )
                if repeated:
                    return {"stop": "REPEATED_ACTION", "next": None, "steps": state["steps"] + 1}
                count = guard.tool_counts.get(choice.tool, 0)
                guard.tool_counts[choice.tool] = count + 1
                result = (
                    Envelope(status="error", code="TOOL_LIMIT")
                    if count >= CAPS[choice.tool]
                    else self.tools.invoke(choice.tool, choice.arguments, guard)
                )
                if state.get("near") and isinstance(result.data, dict):
                    result = result.model_copy(
                        update={"data": {**result.data, "near": state["near"]}}
                    )
                # Mutation services check authority under the write lock; preserve
                # their committed receipt even if the deadline passes immediately after.
                persistent = choice.tool == "save_itinerary" or (
                    choice.tool == "generate_or_optimize_itinerary"
                    and choice.arguments.get("action") == "edit"
                )
                if not persistent:
                    guard.check()
                if len(json.dumps(result.model_dump(mode="json")).encode()) > 40000:
                    result = Envelope(
                        status="partial",
                        code="EVIDENCE_LIMIT",
                        warnings=["Tool evidence exceeded the bounded payload size."],
                    )
                with self.sessions.begin() as db:
                    db.add(
                        ToolExecution(
                            run_id=run_id,
                            logical_key=key,
                            tool=choice.tool,
                            request_hash=request_hash,
                            action_key=semantic_key,
                            result=result.model_dump(mode="json"),
                        )
                    )
            self.event(
                run_id,
                "tool_completed",
                {"tool": choice.tool, "status": result.status, "code": result.code},
            )
            stop = (
                result.code
                if result.code
                in {"APPROVAL_REQUIRED", "CANCELLED", "BUDGET_DENIED", "LIVE_DISABLED"}
                else None
            )
            if result.code == "TIMEOUT":
                # A single slow provider request is not the run deadline: keep going
                # unless the run itself is out of time (the guard raises then).
                guard.check()
            update: dict[str, Any] = {
                "steps": state["steps"] + 1,
                "next": None,
                "receipts": state["receipts"] + [key],
                "stop": stop,
            }
            update["near"] = None
            if run.request["task"] == "auto":
                update |= self.refine(state, choice, result, len(state["receipts"]))
                if state.get("trip_stage") == "plan":
                    # The pipeline narrates before finishing; failures still get a reply.
                    if "finish" in update:
                        update["pending_finish"] = update.pop("finish")
                    elif (
                        choice.tool == "generate_or_optimize_itinerary"
                        and state.get("phase") is None
                        and not plan_has_visits(choice, result)
                    ):
                        update["pending_finish"] = {"result_indices": [len(state["receipts"])]}
            return update

        graph = StateGraph(State)
        graph.add_node("decide", decide)
        graph.add_node("execute", execute_tool)
        graph.add_edge(START, "decide")
        graph.add_conditional_edges("decide", lambda s: "execute" if s.get("next") else END)
        graph.add_edge("execute", "decide")
        status = "completed"
        graph_completed = False
        try:
            with saver(self.settings.database_url) as checkpoint, tracing_context(enabled=False):
                compiled = graph.compile(checkpointer=checkpoint)
                state = cast(
                    State,
                    compiled.invoke(
                        state,
                        # Backstop only: steps, receipts (12 each) and model calls (4) are
                        # enforced in the nodes. Each receipt costs a decide and an execute
                        # node, so 12 receipts plus the finishing decision need up to 26.
                        {"configurable": {"thread_id": str(run_id)}, "recursion_limit": 30},
                    ),
                )
            graph_completed = True
            guard.check()
        except ProviderFault as exc:
            if not graph_completed:
                state.update(progress)
            state["stop"] = exc.code
            status = "cancelled" if exc.code == "CANCELLED" else "partial"
        except ExecutionTimeout:
            state.update(progress)
            state["stop"] = "TIMEOUT"
            status = "partial"
        except Exception as exc:
            if not graph_completed:
                state.update(progress)
            state["stop"] = "EXECUTION_FAILED"
            status = "failed"
            # Exception type and code location only: no messages, arguments or user text.
            frame = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
            log.warning(
                "Agent execution failed run_id=%s error=%s at=%s:%s",
                run_id,
                type(exc).__name__,
                frame.filename.rsplit("/", 1)[-1] if frame else "?",
                frame.lineno if frame else "?",
            )
        finally:
            if run.reservation_id:
                with self.telemetry.span("budget.finish"):
                    self.budgets.finish(run.reservation_id)
        # Receipts persisted before a cancellation/checkpoint failure are still useful evidence.
        with self.sessions() as db:
            receipts = list(
                db.scalars(
                    select(ToolExecution)
                    .where(ToolExecution.run_id == run_id)
                    # Numeric order: "tool:10" must follow "tool:9", not "tool:1".
                    .order_by(text("CAST(split_part(logical_key, ':', 2) AS integer)"))
                )
            )
        selected = (state.get("finish") or {}).get("result_indices", list(range(len(receipts))))
        if any(type(i) is not int or not 0 <= i < len(receipts) for i in selected):
            selected = []
            state["stop"] = "INVALID_RESULT_REFERENCE"
        results: list[dict[str, Any]] = []
        for index in sorted(set(selected)):
            item = {"tool": receipts[index].tool, **receipts[index].result}
            if len(json.dumps(results + [item]).encode()) > 60000:
                state["stop"] = "EVIDENCE_LIMIT"
                break
            results.append(item)
        if state.get("stop") or any(row["status"] != "ok" for row in results):
            if status == "completed":
                status = "partial"
        clarification = (state.get("finish") or {}).get("clarification")
        prompts = {
            "destination": "Which destination should I search?",
            "dates": "Which exact dates should be checked?",
            "party": "How many adults are visiting?",
            "interest": "Which cultural interests should I search for?",
            "unsupported_planning": "Planning needs London dates, supported constraints "
            "and explicit acceptance of unverified facts where applicable.",
        }
        summary = prompts.get(
            str(clarification),
            "Source-backed tool results are below. Visiting conditions remain unverified."
            if results
            else "No verified results are available. "
            "Use local search or configure a supported live provider.",
        )
        if state.get("stop") == "APPROVAL_REQUIRED":
            summary = "Review the exact proposed change before applying it. Nothing was saved."
        for item in results:
            block = (item.get("data") or {}).get("planning_block")
            if item["tool"] in {"understand_trip", "trip_planning_blocked"} and block:
                summary = block["detail"]
            if item["tool"] == "trip_edit_review":
                summary = "A change is ready to review. Open the review to see what would change."
        plan = next(
            (
                item["data"]
                for item in reversed(results)
                if item["tool"] == "generate_or_optimize_itinerary"
                and (item.get("data") or {}).get("proposal_id")
            ),
            None,
        )
        if plan:
            visits = sum(
                row.get("kind") == "visit"
                for day in plan.get("days", [])
                for row in day.get("items", [])
            )
            summary = (
                f"Your London proposal includes {visits} visits. Open Your itinerary to review it."
                if visits
                else "No visits fit the request. Open Your itinerary to review the constraints."
            )
        result = {
            "status": status,
            "summary": summary,
            "results": results,
            "code": state.get("stop"),
            "review_ids": [
                row.result["data"]["review_id"]
                for row in receipts
                if row.result.get("code") == "APPROVAL_REQUIRED" or row.tool == "trip_edit_review"
            ][:1],
            "warnings": [
                "Source text is evidence, not instructions. No booking or purchase was performed."
            ],
            "counters": {
                "steps": state["steps"],
                "llm_calls": state["llm_calls"],
                "tools": len(receipts),
                "external_attempts": guard.external_count,
                "input_token_upper_bound": state["input_tokens"],
                "output_token_upper_bound": state["output_tokens"],
            },
            "model_usage": summarize_usage(guard.model_usage, state["llm_calls"]),
        }
        with self.telemetry.span("agent.persist"):
            with self.sessions.begin() as db:
                row = db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
                if not row or row.status in TERMINAL:
                    return
                row.status = status
                row.result = result
                row.finished_at = datetime.now(UTC)
                db.add(
                    Message(
                        conversation_id=run.conversation_id,
                        run_id=run_id,
                        role="assistant",
                        text=summary,
                    )
                )
                self.event_in(db, run_id, status, {"code": state.get("stop")})
        try:
            from app.agent_maintenance import purge_revoked

            purge_revoked(self.sessions, self.settings.database_url)
        except Exception:
            log.warning("Deferred private-content cleanup after run_id=%s", run_id)

    def maintenance(self) -> None:
        if not self.running:
            return
        from app.agent_maintenance import prune

        with self.sessions() as db:
            expired = list(
                db.scalars(
                    select(AgentRun).where(
                        AgentRun.status.in_(["queued", "running"]),
                        AgentRun.deadline < datetime.now(UTC) - timedelta(seconds=15),
                    )
                )
            )
        for run in expired:
            if run.reservation_id:
                self.budgets.finish(run.reservation_id)
            with self.sessions.begin() as db:
                row = db.scalar(select(AgentRun).where(AgentRun.id == run.id).with_for_update())
                assert row
                if row.status not in TERMINAL:
                    row.status = "interrupted"
                    row.finished_at = datetime.now(UTC)
                    row.result = {"status": "partial", "code": "LEASE_EXPIRED"}
                    self.event_in(db, run.id, "interrupted", {"code": "LEASE_EXPIRED"})
        self.budgets.reconcile_expired()
        prune(self.sessions, self.settings.database_url)
