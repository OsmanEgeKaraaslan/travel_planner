"""Owned server-generated proposals and immutable itinerary revisions."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, Identity


class PlanProposal(Identity, Base):
    __tablename__ = "plan_proposals"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("destinations.id"))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Itinerary(Identity, Base):
    __tablename__ = "itineraries"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("destinations.id"))
    latest_revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint("latest_revision >= 1", name="itinerary_revision_positive"),
        UniqueConstraint("id", "principal_id", name="itinerary_owner_key"),
    )


class ItineraryVersion(Base):
    __tablename__ = "itinerary_versions"
    itinerary_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    base_revision: Mapped[int | None] = mapped_column(Integer)
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(unique=True)
    save_key: Mapped[str] = mapped_column(String(100))
    request_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(
            ["itinerary_id", "principal_id"],
            ["itineraries.id", "itineraries.principal_id"],
            name="version_owner_fk",
        ),
        UniqueConstraint("principal_id", "save_key", name="itinerary_save_key"),
        CheckConstraint(
            "(revision=1 AND base_revision IS NULL) OR "
            "(revision>1 AND base_revision IS NOT NULL AND base_revision=revision-1)",
            name="version_chain",
        ),
    )
