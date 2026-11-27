import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Identity:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class Principal(Identity, Base):
    __tablename__ = "principals"
    kind: Mapped[str] = mapped_column(String(16), default="anonymous")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (CheckConstraint("kind IN ('anonymous', 'invite')", name="principal_kind"),)


class BrowserSession(Identity, Base):
    __tablename__ = "sessions"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Draft(Identity, Base):
    """Small owned resource for foundation checks; not an itinerary or production POI."""

    __tablename__ = "drafts"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))


class Destination(Identity, Base):
    __tablename__ = "destinations"
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(220), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("destinations.id"))
    country_code: Mapped[str] = mapped_column(String(2))
    timezone: Mapped[str] = mapped_column(String(64))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    coverage: Mapped[str] = mapped_column(String(24), default="discovery_only")
    status: Mapped[str] = mapped_column(String(16), default="quarantined")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="destination_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="destination_longitude"),
        CheckConstraint("kind IN ('city','region')", name="destination_kind"),
        CheckConstraint("coverage IN ('discovery_only','planning_supported')", name="coverage"),
        CheckConstraint("status IN ('active','quarantined','retired')", name="destination_status"),
    )


class Place(Identity, Base):
    __tablename__ = "places"
    name: Mapped[str] = mapped_column(String(200))
    primary_category: Mapped[str] = mapped_column(String(64), index=True)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="quarantined")
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("places.id"))
    # Wikidata sitelink count (how widely the place is described); ranking signal only.
    popularity: Mapped[int] = mapped_column(Integer, default=0, server_default="0", index=True)
    # Commons thumbnail with creator/licence; only stored when attribution is complete.
    image: Mapped[dict[str, str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # OpenStreetMap opening_hours with sources and retrieval time (ingestion.hours);
    # volatile, so never part of embedded text.
    opening_hours: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    __table_args__ = (
        CheckConstraint("popularity BETWEEN 0 AND 10000", name="place_popularity"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="place_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="place_longitude"),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinate_pair"),
        CheckConstraint("status IN ('active','quarantined','retired')", name="place_status"),
        CheckConstraint("status != 'active' OR latitude IS NOT NULL", name="active_coordinates"),
        CheckConstraint("merged_into_id IS NULL OR merged_into_id != id", name="not_self_merged"),
    )


class DestinationPlace(Base):
    __tablename__ = "destination_places"
    destination_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("destinations.id"), primary_key=True
    )
    place_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("places.id"), primary_key=True)
    relationship: Mapped[str] = mapped_column(String(16), default="within")
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        CheckConstraint("relationship IN ('within','nearby')", name="destination_relationship"),
        Index(
            "one_primary_destination", "place_id", unique=True, postgresql_where=text("is_primary")
        ),
    )


class BudgetAccount(Identity, Base):
    __tablename__ = "budget_accounts"
    scope: Mapped[str] = mapped_column(String(24))
    owner_key: Mapped[str] = mapped_column(String(100))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unit: Mapped[str] = mapped_column(String(16))
    cap: Mapped[int] = mapped_column(BigInteger)
    spent: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved: Mapped[int] = mapped_column(BigInteger, default=0)
    __table_args__ = (
        UniqueConstraint("scope", "owner_key", "period_start", "unit", name="account_period"),
        CheckConstraint("cap >= 0 AND spent >= 0 AND reserved >= 0", name="nonnegative_budget"),
        CheckConstraint("spent + reserved <= cap", name="budget_ceiling"),
        CheckConstraint("period_end > period_start", name="account_period_order"),
        CheckConstraint("unit IN ('usd_micro','credit','request')", name="budget_unit"),
        CheckConstraint(
            "scope IN ('global_month','global_day','principal_day',"
            "'provider_day','ingestion_month')",
            name="budget_scope",
        ),
    )


class Reservation(Identity, Base):
    __tablename__ = "usage_reservations"
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("principals.id"))
    key: Mapped[str] = mapped_column(String(100))
    request_hash: Mapped[str] = mapped_column(String(64))
    pricing_version: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(16), default="open")
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        UniqueConstraint("principal_id", "key", name="reservation_key"),
        CheckConstraint("state IN ('open','settled')", name="reservation_state"),
    )


class Allocation(Base):
    __tablename__ = "reservation_allocations"
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usage_reservations.id"),
        primary_key=True,
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("budget_accounts.id"), primary_key=True
    )
    amount: Mapped[int] = mapped_column(BigInteger)
    consumed: Mapped[int] = mapped_column(BigInteger, default=0)
    __table_args__ = (
        CheckConstraint("amount > 0 AND consumed BETWEEN 0 AND amount", name="allocation_bounds"),
    )


class Dispatch(Identity, Base):
    """Internal fake-dispatch boundary; contains no provider execution."""

    __tablename__ = "usage_dispatches"
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usage_reservations.id"), index=True
    )
    key: Mapped[str] = mapped_column(String(100))
    request_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="dispatched")
    __table_args__ = (
        UniqueConstraint("reservation_id", "key", name="dispatch_key"),
        CheckConstraint("state IN ('dispatched','settled')", name="dispatch_state"),
    )


class DispatchExposure(Base):
    __tablename__ = "dispatch_exposures"
    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usage_dispatches.id"), primary_key=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("budget_accounts.id"), primary_key=True
    )
    maximum: Mapped[int] = mapped_column(BigInteger)
    actual: Mapped[int | None] = mapped_column(BigInteger)
    __table_args__ = (
        CheckConstraint(
            "maximum > 0 AND (actual IS NULL OR actual BETWEEN 0 AND maximum)",
            name="exposure_bounds",
        ),
    )


class LedgerEvent(Identity, Base):
    __tablename__ = "usage_ledger"
    reservation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usage_reservations.id"))
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("budget_accounts.id"))
    event_key: Mapped[str] = mapped_column(String(150))
    kind: Mapped[str] = mapped_column(String(16))
    amount: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("reservation_id", "account_id", "event_key", name="ledger_event"),
        CheckConstraint("amount >= 0", name="ledger_amount"),
        CheckConstraint("kind IN ('reserve','consume','release')", name="ledger_kind"),
    )


class RuntimeControl(Base):
    __tablename__ = "runtime_controls"
    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text)
