"""Content retention and deletion; never dispatches model/provider work."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.agent_models import (
    AgentRun,
    Conversation,
    Message,
    ProviderMinute,
    RunEvent,
    ToolExecution,
)
from app.checkpoints import saver
from app.models import Principal


def purge_revoked(sessions: sessionmaker[Session], url: str) -> int:
    with sessions() as db:
        owners = list(
            db.scalars(
                select(Principal.id)
                .where(
                    (Principal.revoked_at.is_not(None))
                    | (Principal.expires_at <= datetime.now(UTC))
                )
                .limit(100)
            )
        )
    removed = 0
    for owner in owners:
        with sessions() as db:
            active = db.scalar(
                select(AgentRun.id)
                .where(AgentRun.principal_id == owner, AgentRun.status.in_(["queued", "running"]))
                .limit(1)
            )
            ids = list(db.scalars(select(AgentRun.id).where(AgentRun.principal_id == owner)))
        if active:
            continue  # Worker cancellation settles exposure before deleting its state.
        if ids:
            with saver(url) as checkpoint:
                for run_id in ids:
                    checkpoint.delete_thread(str(run_id))
        with sessions.begin() as db:
            for model in (ToolExecution, RunEvent, Message):
                db.execute(delete(model).where(model.run_id.in_(ids)))
            db.execute(delete(AgentRun).where(AgentRun.principal_id == owner))
            db.execute(delete(Conversation).where(Conversation.principal_id == owner))
        removed += len(ids)
    return removed


def prune(sessions: sessionmaker[Session], url: str) -> dict[str, Any]:
    now = datetime.now(UTC)
    with sessions() as db:
        ids = list(
            db.scalars(
                select(AgentRun.id)
                .where(
                    AgentRun.finished_at < now - timedelta(days=7),
                    AgentRun.request["redacted"].as_boolean().is_distinct_from(True),
                )
                .limit(100)
            )
        )
    if ids:
        with saver(url) as checkpoint:
            for run_id in ids:
                checkpoint.delete_thread(str(run_id))
        with sessions.begin() as db:
            db.execute(delete(ToolExecution).where(ToolExecution.run_id.in_(ids)))
            db.execute(delete(RunEvent).where(RunEvent.run_id.in_(ids)))
            db.execute(
                update(AgentRun)
                .where(AgentRun.id.in_(ids))
                .values(
                    request={"redacted": True},
                    result={
                        "status": "partial",
                        "code": "RETENTION_EXPIRED",
                        "summary": "Run content expired.",
                    },
                )
            )
    with sessions.begin() as db:
        db.execute(delete(Message).where(Message.created_at < now - timedelta(days=30)))
        db.execute(delete(ProviderMinute).where(ProviderMinute.period < now - timedelta(days=7)))
    return {"run_payloads_redacted": len(ids), "revoked_runs_removed": purge_revoked(sessions, url)}
