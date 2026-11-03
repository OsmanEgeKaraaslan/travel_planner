import asyncio
import json
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, tuple_
from starlette.background import BackgroundTask

from app.agent import TERMINAL, AgentError, AgentService
from app.agent_contracts import (
    ConversationHistory,
    ConversationInput,
    ConversationView,
    DetailsEnvelope,
    MessageView,
    RunView,
    Submission,
    TurnInput,
)
from app.agent_models import AgentRun, Conversation, Message, RunEvent
from app.models import BudgetAccount, Principal


def run_view(run: AgentRun) -> RunView:
    return RunView(
        id=run.id,
        conversation_id=run.conversation_id,
        status=run.status,
        mode=run.mode,
        cancel_requested=run.cancel_requested,
        created_at=run.created_at,
        deadline=run.deadline,
        finished_at=run.finished_at,
        result=run.result or None,
    )


def install_agent_api(app: FastAPI, service: AgentService, principal: Any) -> None:
    streams: dict[str, uuid.UUID] = {}
    stream_lock = threading.Lock()

    @app.post("/api/v1/conversations", response_model=ConversationView, status_code=201)
    def create_conversation(
        body: ConversationInput, owner: Principal = Depends(principal)
    ) -> ConversationView:
        with service.sessions.begin() as db:
            db.scalar(select(Principal).where(Principal.id == owner.id).with_for_update())
            # Bounded retained resources, including clients that repeatedly create new chats.
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(Conversation)
                    .where(Conversation.principal_id == owner.id)
                )
                or 0
            )
            if count >= 50:
                raise AgentError(429, "CONVERSATION_LIMIT")
            conversation = Conversation(principal_id=owner.id, title=body.title)
            db.add(conversation)
            db.flush()
            return ConversationView(
                id=conversation.id, title=conversation.title, created_at=conversation.created_at
            )

    @app.get("/api/v1/conversations/{conversation_id}", response_model=ConversationHistory)
    def conversation_history(
        conversation_id: uuid.UUID,
        before: uuid.UUID | None = None,
        limit: int = Query(default=20, ge=1, le=50),
        owner: Principal = Depends(principal),
    ) -> ConversationHistory:
        with service.sessions() as db:
            conversation = service.owned(db, Conversation, conversation_id, owner.id)
            query = select(Message).where(Message.conversation_id == conversation_id)
            if before:
                cursor = db.scalar(
                    select(Message).where(
                        Message.id == before, Message.conversation_id == conversation_id
                    )
                )
                if cursor is None:
                    raise AgentError(404, "NOT_FOUND")
                query = query.where(
                    tuple_(Message.created_at, Message.id) < (cursor.created_at, cursor.id)
                )
            rows = list(
                db.scalars(
                    query.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit + 1)
                )
            )
            messages = list(reversed(rows[:limit]))
            return ConversationHistory(
                id=conversation.id,
                title=conversation.title,
                created_at=conversation.created_at,
                messages=[
                    MessageView(
                        id=m.id, run_id=m.run_id, role=m.role, text=m.text, created_at=m.created_at
                    )
                    for m in messages
                ],
                older_than=messages[0].id if len(rows) > limit else None,
            )

    @app.post(
        "/api/v1/conversations/{conversation_id}/messages",
        response_model=Submission,
        status_code=202,
    )
    def submit_turn(
        conversation_id: uuid.UUID,
        body: TurnInput,
        request: Request,
        idempotency_key: str = Header(alias="Idempotency-Key"),
        owner: Principal = Depends(principal),
        turnstile_token: str | None = Header(
            default=None, alias="X-Turnstile-Token", max_length=2048
        ),
    ) -> Submission:
        run_id, created = service.admit(
            owner.id,
            conversation_id,
            idempotency_key,
            body,
            request.client.host if request.client else "unknown",
            turnstile_token=turnstile_token,
        )
        if created:
            service.launch(run_id)
        return Submission(
            run_id=run_id,
            events_url=f"/api/v1/runs/{run_id}/events",
            status_url=f"/api/v1/runs/{run_id}",
            replayed=not created,
        )

    @app.get("/api/v1/runs/{run_id}", response_model=RunView)
    def get_run(run_id: uuid.UUID, owner: Principal = Depends(principal)) -> RunView:
        with service.sessions() as db:
            return run_view(service.owned(db, AgentRun, run_id, owner.id))

    @app.post("/api/v1/runs/{run_id}/cancel", response_model=RunView, status_code=202)
    def cancel_run(run_id: uuid.UUID, owner: Principal = Depends(principal)) -> RunView:
        with service.sessions.begin() as db:
            run = db.scalar(
                select(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.principal_id == owner.id)
                .with_for_update()
            )
            if not run:
                raise AgentError(404, "NOT_FOUND")
            if run.status not in TERMINAL or run.result.get("review_ids"):
                run.cancel_requested = True
            return run_view(run)

    @app.get("/api/v1/runs/{run_id}/events")
    async def events(
        run_id: uuid.UUID,
        request: Request,
        last_event_id: str = Header(default="0"),
        owner: Principal = Depends(principal),
    ) -> StreamingResponse:
        if not last_event_id.isascii() or not last_event_id.isdecimal() or len(last_event_id) > 8:
            raise AgentError(422, "INVALID_EVENT_CURSOR")
        with service.sessions() as db:
            service.owned(db, AgentRun, run_id, owner.id)
        token = str(uuid.uuid4())
        with stream_lock:
            if len(streams) >= 4 or sum(value == owner.id for value in streams.values()) >= 2:
                raise AgentError(429, "STREAM_LIMIT")
            streams[token] = owner.id

        def release() -> None:
            with stream_lock:
                streams.pop(token, None)

        async def stream() -> Any:
            cursor = int(last_event_id)
            ticks = 0
            try:
                while not await request.is_disconnected():
                    with service.sessions() as db:
                        current = db.get(Principal, owner.id)
                        if (
                            not current
                            or current.revoked_at
                            or current.expires_at <= datetime.now(UTC)
                        ):
                            return
                        run = service.owned(db, AgentRun, run_id, owner.id)
                        rows = list(
                            db.scalars(
                                select(RunEvent)
                                .where(RunEvent.run_id == run_id, RunEvent.sequence > cursor)
                                .order_by(RunEvent.sequence)
                                .limit(30)
                            )
                        )
                        terminal = run.status in TERMINAL
                    for event in rows:
                        cursor = event.sequence
                        yield (
                            f"id: {cursor}\nevent: {event.kind}\ndata: {json.dumps(event.data)}\n\n"
                        )
                    if terminal and len(rows) < 30:
                        return
                    ticks += 1
                    if ticks % 40 == 0:
                        yield ": heartbeat\n\n"
                    await asyncio.sleep(0.25)
            finally:
                release()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            background=BackgroundTask(release),
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/v1/quota")
    def quota(owner: Principal = Depends(principal)) -> dict[str, Any]:
        day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        with service.sessions() as db:
            used = (
                db.scalar(
                    select(func.count())
                    .select_from(AgentRun)
                    .where(
                        AgentRun.principal_id == owner.id,
                        AgentRun.mode == "live",
                        AgentRun.created_at >= day,
                    )
                )
                or 0
            )
            budgets = [
                {
                    "scope": a.scope,
                    "unit": a.unit,
                    "cap": a.cap,
                    "spent": a.spent,
                    "reserved": a.reserved,
                    "remaining": a.cap - a.spent - a.reserved,
                }
                for a in db.scalars(
                    select(BudgetAccount).where(
                        BudgetAccount.scope == "principal_day",
                        BudgetAccount.owner_key == str(owner.id),
                        BudgetAccount.period_start == day,
                    )
                )
            ]
            return {
                "live_enabled": service.live_enabled(),
                "live_turns_used": used,
                "live_turn_limit": 20 if owner.kind == "invite" else 3,
                "budgets": budgets,
            }

    @app.get("/api/v1/places/{place_id}", response_model=DetailsEnvelope)
    def place_details(place_id: uuid.UUID, request: Request) -> DetailsEnvelope:
        if not app.state.search_admission.admit(
            request.client.host if request.client else "unknown"
        ):
            raise AgentError(429, "RATE_LIMITED")
        places = service.tools.details([place_id])
        if not places:
            raise AgentError(404, "NOT_FOUND")
        return DetailsEnvelope.model_validate({"status": "ok", "data": {"places": places}})

    @app.get("/api/v1/demo/scenarios")
    def demo_scenarios() -> dict[str, Any]:
        data = app.state.demo
        if not data:
            raise AgentError(503, "DEMO_UNAVAILABLE")
        return {
            "version": data["version"],
            "mode": "demo",
            "live_execution": False,
            "scenarios": [{"slug": s["slug"], "title": s["title"]} for s in data["scenarios"]],
        }

    @app.get("/api/v1/demo/scenarios/{slug}")
    def demo_scenario(slug: str) -> dict[str, Any]:
        data = app.state.demo
        if not data:
            raise AgentError(503, "DEMO_UNAVAILABLE")
        selected = next((s for s in data["scenarios"] if s["slug"] == slug), None)
        if not selected:
            raise AgentError(404, "NOT_FOUND")
        return {
            "version": data["version"],
            "mode": "demo",
            "live_execution": False,
            "generated_at": data["generated_at"],
            "warnings": data["warnings"],
            "scenario": selected,
        }
