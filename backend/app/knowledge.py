"""Phase 2 persistence models; registered in app.models for Alembic metadata."""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, Identity


class SourceRecord(Identity, Base):
    __tablename__ = "source_records"
    provider: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(300))
    revision: Mapped[str] = mapped_column(String(40))
    canonical_url: Mapped[str] = mapped_column(Text)
    modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_refresh_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    licence: Mapped[str] = mapped_column(String(64))
    licence_url: Mapped[str] = mapped_column(Text)
    attribution: Mapped[dict[str, Any]] = mapped_column(JSONB)
    permissions: Mapped[dict[str, bool]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(24), default="active")
    missing_count: Mapped[int] = mapped_column(Integer, default=0)
    destination_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("destinations.id"), index=True
    )
    place_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("places.id"), index=True)
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="source_external_identity"),
        CheckConstraint("num_nonnulls(destination_id, place_id) <= 1", name="source_owner"),
        CheckConstraint("missing_count >= 0", name="source_missing_nonnegative"),
        CheckConstraint("status IN ('active','missing','restricted')", name="source_status"),
    )


class SourceAssertion(Identity, Base):
    __tablename__ = "source_assertions"
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), index=True)
    revision: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(100))
    value: Mapped[Any] = mapped_column(JSONB)
    pointer: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("source_id", "revision", "key", name="assertion_revision"),)


class SemanticDocument(Identity, Base):
    __tablename__ = "semantic_documents"
    destination_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("destinations.id"), index=True
    )
    place_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("places.id"), index=True)
    language: Mapped[str] = mapped_column(String(8), default="en")
    text: Mapped[str] = mapped_column(Text)
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english'::regconfig, text)", persisted=True)
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    template_version: Mapped[str] = mapped_column(String(32))
    manifest: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        Index("ix_document_search", "search_vector", postgresql_using="gin"),
        CheckConstraint("num_nonnulls(destination_id, place_id) = 1", name="document_exact_owner"),
    )


class DocumentEvidence(Base):
    __tablename__ = "document_evidence"
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("semantic_documents.id"), primary_key=True
    )
    assertion_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_assertions.id"), primary_key=True
    )


class EmbeddingProfile(Identity, Base):
    __tablename__ = "embedding_profiles"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    model: Mapped[str] = mapped_column(String(150))
    revision: Mapped[str] = mapped_column(String(64))
    dimension: Mapped[int] = mapped_column(Integer)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    __table_args__ = (CheckConstraint("dimension = 384", name="embedding_dimension"),)


class DocumentEmbedding(Base):
    __tablename__ = "document_embeddings"
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("semantic_documents.id"), primary_key=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("embedding_profiles.id"), primary_key=True
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    vector: Mapped[Any] = mapped_column(Vector(384))


class IngestionRun(Identity, Base):
    __tablename__ = "ingestion_runs"
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    configuration_hash: Mapped[str] = mapped_column(String(64))
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','interrupted','completed','failed')", name="run_status"
        ),
    )


class IngestionIssue(Identity, Base):
    __tablename__ = "ingestion_issues"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_runs.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(64))
    details: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("run_id", "external_id", "kind", name="ingestion_issue_key"),
    )


class EntityTag(Identity, Base):
    __tablename__ = "entity_tags"
    destination_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("destinations.id"), index=True
    )
    place_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("places.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(200))
    assertion_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_assertions.id"))
    __table_args__ = (
        CheckConstraint("num_nonnulls(destination_id, place_id) = 1", name="tag_exact_owner"),
        CheckConstraint("kind IN ('type','style','period','theme')", name="tag_kind"),
    )


class GuideListing(Identity, Base):
    """A Wikivoyage London guide listing (CC BY-SA); never a catalogue place itself."""

    __tablename__ = "guide_listings"
    page: Mapped[str] = mapped_column(String(200))
    revision: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(200))
    qid: Mapped[str | None] = mapped_column(String(16), index=True)
    category: Mapped[str] = mapped_column(String(64))
    latitude: Mapped[float | None] = mapped_column(nullable=True)
    longitude: Mapped[float | None] = mapped_column(nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    hours: Mapped[str | None] = mapped_column(String(200), nullable=True)
    price: Mapped[str | None] = mapped_column(String(200), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    licence: Mapped[str] = mapped_column(String(32))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("page", "name", name="guide_listing_identity"),
        CheckConstraint("kind IN ('see','do','buy')", name="guide_listing_kind"),
    )


class Area(Identity, Base):
    """A London district, borough or the City (Wikidata, CC0); never a catalogue place.

    Used to read where a traveller stays and which parts of London to keep to or avoid.
    """

    __tablename__ = "areas"
    qid: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[list[str]] = mapped_column(JSONB)
    kind: Mapped[str] = mapped_column(String(16))
    latitude: Mapped[float] = mapped_column()
    longitude: Mapped[float] = mapped_column()
    radius_m: Mapped[int] = mapped_column(Integer)
    licence: Mapped[str] = mapped_column(String(32))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("kind IN ('area','borough','city')", name="area_kind"),
        CheckConstraint("radius_m BETWEEN 300 AND 8000", name="area_radius"),
    )
