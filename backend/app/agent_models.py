"""Owned Phase 4 state. Tool payloads/checkpoints have a separate short retention."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, Identity


class Conversation(Identity, Base):
    __tablename__ = "conversations"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("id", "principal_id", name="conversation_owner_key"),)


class AgentRun(Identity, Base):
    __tablename__ = "agent_runs"
    conversation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    network_key: Mapped[str] = mapped_column(String(64), index=True)
    request_key: Mapped[str] = mapped_column(String(100))
    request_hash: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("usage_reservations.id"))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "principal_id"], ["conversations.id", "conversations.principal_id"]
        ),
        UniqueConstraint("principal_id", "request_key", name="agent_request_key"),
        UniqueConstraint("id", "principal_id", name="run_owner_key"),
        CheckConstraint(
            "status IN ('queued','running','completed','partial','failed',"
            "'cancelled','interrupted')",
            name="agent_run_status",
        ),
        CheckConstraint("mode IN ('local','live')", name="agent_run_mode"),
    )


class Message(Identity, Base):
    __tablename__ = "conversation_messages"
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("run_id", "role", name="run_message_role"),
        CheckConstraint("role IN ('user','assistant')", name="message_role"),
    )


class RunEvent(Identity, Base):
    __tablename__ = "run_events"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("run_id", "sequence", name="run_event_sequence"),)


class ToolExecution(Identity, Base):
    __tablename__ = "tool_executions"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    logical_key: Mapped[str] = mapped_column(String(80))
    tool: Mapped[str] = mapped_column(String(60))
    request_hash: Mapped[str] = mapped_column(String(64))
    action_key: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("run_id", "logical_key", name="logical_tool_call"),
        UniqueConstraint("run_id", "action_key", name="distinct_run_action"),
    )


class MutationReview(Identity, Base):
    __tablename__ = "mutation_reviews"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    tool: Mapped[str] = mapped_column(String(40))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    action_hash: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    decision_hash: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "principal_id"],
            ["agent_runs.id", "agent_runs.principal_id"],
            ondelete="CASCADE",
            name="review_run_owner_fk",
        ),
        UniqueConstraint("run_id", "request_hash", name="run_review_request"),
        CheckConstraint("status IN ('pending','applied','rejected')", name="review_status"),
        CheckConstraint(
            "tool IN ('generate_or_optimize_itinerary','save_itinerary')", name="review_tool"
        ),
        CheckConstraint(
            "(status='pending' AND decision_hash IS NULL AND result IS NULL) OR "
            "(status='rejected' AND decision_hash IS NOT NULL AND result IS NULL) OR "
            "(status='applied' AND decision_hash IS NOT NULL AND result IS NOT NULL)",
            name="review_decision_state",
        ),
    )


class ProviderMinute(Base):
    __tablename__ = "provider_minute_usage"
    provider: Mapped[str] = mapped_column(String(30), primary_key=True)
    period: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (
        CheckConstraint("requests>=0 AND failures>=0", name="provider_minute_nonnegative"),
    )
