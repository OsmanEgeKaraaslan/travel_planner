"""Transactional accounting primitives. No provider or HTTP execution lives here."""

import hashlib
import json
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    Allocation,
    BudgetAccount,
    Dispatch,
    DispatchExposure,
    LedgerEvent,
    Reservation,
)


class BudgetError(Exception):
    pass


class Conflict(BudgetError):
    pass


def fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def check_amounts(amounts: dict[uuid.UUID, int]) -> None:
    if not amounts or any(type(v) is not int or v <= 0 for v in amounts.values()):
        raise BudgetError("Positive integer allocations are required")


class Budgets:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    @staticmethod
    def accounts(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, BudgetAccount]:
        rows = db.scalars(
            select(BudgetAccount)
            .where(BudgetAccount.id.in_(ids))
            .order_by(BudgetAccount.id)
            .with_for_update()
        ).all()
        if len(rows) != len(ids):
            raise BudgetError("Unknown budget account")
        return {row.id: row for row in rows}

    def reserve(
        self,
        principal_id: uuid.UUID,
        key: str,
        amounts: dict[uuid.UUID, int],
        pricing_version: str,
        lease_expires_at: datetime,
        *,
        session: Session | None = None,
    ) -> uuid.UUID:
        check_amounts(amounts)
        if not key or len(key) > 100 or not pricing_version or len(pricing_version) > 100:
            raise BudgetError("A bounded request key and pricing version are required")
        if lease_expires_at.tzinfo is None or lease_expires_at <= datetime.now(UTC):
            raise BudgetError("Future timezone-aware lease required")
        payload_hash = fingerprint(
            {
                "amounts": {str(k): v for k, v in amounts.items()},
                "pricing": pricing_version,
            }
        )
        lock_key = int.from_bytes(
            hashlib.sha256(f"{principal_id}:{key}".encode()).digest()[:8],
            signed=True,
        )
        with nullcontext(session) if session is not None else self.sessions.begin() as db:
            # Serialize identical keys even before the reservation row exists.
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
            existing = db.scalar(
                select(Reservation).where(
                    Reservation.principal_id == principal_id,
                    Reservation.key == key,
                )
            )
            if existing:
                if existing.request_hash != payload_hash:
                    raise Conflict("Request key reused with different allocations")
                return existing.id
            accounts = self.accounts(db, list(amounts))
            now = datetime.now(UTC)
            for account_id, amount in amounts.items():
                account = accounts[account_id]
                if not account.period_start <= now < account.period_end:
                    raise BudgetError("Budget period is not current")
                if account.spent + account.reserved + amount > account.cap:
                    raise BudgetError("Budget exhausted")
            reservation = Reservation(
                principal_id=principal_id,
                key=key,
                request_hash=payload_hash,
                pricing_version=pricing_version,
                lease_expires_at=lease_expires_at,
            )
            db.add(reservation)
            db.flush()
            for account_id, amount in amounts.items():
                accounts[account_id].reserved += amount
                db.add(
                    Allocation(
                        reservation_id=reservation.id,
                        account_id=account_id,
                        amount=amount,
                        consumed=0,
                    )
                )
                db.add(
                    LedgerEvent(
                        reservation_id=reservation.id,
                        account_id=account_id,
                        event_key="reserve",
                        kind="reserve",
                        amount=amount,
                    )
                )
            return reservation.id

    @staticmethod
    def locked_reservation(db: Session, reservation_id: uuid.UUID) -> Reservation:
        reservation = db.scalar(
            select(Reservation)
            .where(
                Reservation.id == reservation_id,
            )
            .with_for_update()
        )
        if reservation is None:
            raise BudgetError("Unknown reservation")
        return reservation

    def dispatch(
        self,
        reservation_id: uuid.UUID,
        key: str,
        maximums: dict[uuid.UUID, int],
        *,
        session: Session | None = None,
    ) -> uuid.UUID:
        """Persist worst-case exposure BEFORE an external action; Phase 1 only simulates it."""
        check_amounts(maximums)
        if not key or len(key) > 100:
            raise BudgetError("Bounded dispatch key required")
        payload_hash = fingerprint({str(k): v for k, v in maximums.items()})
        with nullcontext(session) if session is not None else self.sessions.begin() as db:
            reservation = self.locked_reservation(db, reservation_id)
            existing = db.scalar(
                select(Dispatch).where(
                    Dispatch.reservation_id == reservation_id,
                    Dispatch.key == key,
                )
            )
            if existing:
                if existing.request_hash != payload_hash:
                    raise Conflict("Dispatch key reused with different exposure")
                return existing.id
            if reservation.state != "open" or reservation.lease_expires_at <= datetime.now(UTC):
                raise BudgetError("Reservation closed or expired")
            allocations = {
                a.account_id: a
                for a in db.scalars(
                    select(Allocation).where(
                        Allocation.reservation_id == reservation_id,
                    )
                )
            }
            pending: dict[uuid.UUID, int] = {}
            for exposure in db.scalars(
                select(DispatchExposure)
                .join(
                    Dispatch,
                    Dispatch.id == DispatchExposure.dispatch_id,
                )
                .where(Dispatch.reservation_id == reservation_id, Dispatch.state == "dispatched")
            ):
                pending[exposure.account_id] = (
                    pending.get(exposure.account_id, 0) + exposure.maximum
                )
            for account_id, maximum in maximums.items():
                allocation = allocations.get(account_id)
                if allocation is None or (
                    allocation.consumed + pending.get(account_id, 0) + maximum > allocation.amount
                ):
                    raise BudgetError("Dispatch exceeds remaining reservation")
            dispatch = Dispatch(reservation_id=reservation_id, key=key, request_hash=payload_hash)
            db.add(dispatch)
            db.flush()
            for account_id, maximum in maximums.items():
                db.add(
                    DispatchExposure(
                        dispatch_id=dispatch.id, account_id=account_id, maximum=maximum
                    )
                )
            return dispatch.id

    def settle_dispatch(self, dispatch_id: uuid.UUID, actuals: dict[uuid.UUID, int] | None) -> None:
        """None means unknown bill: consume full exposure, never assume a timeout is free."""
        with self.sessions.begin() as db:
            dispatch = db.get(Dispatch, dispatch_id)
            if dispatch is None:
                raise BudgetError("Unknown dispatch")
            self.locked_reservation(db, dispatch.reservation_id)
            db.refresh(dispatch)
            self._settle(db, dispatch, actuals)

    def _settle(
        self,
        db: Session,
        dispatch: Dispatch,
        actuals: dict[uuid.UUID, int] | None,
    ) -> None:
        exposures = list(
            db.scalars(
                select(DispatchExposure).where(
                    DispatchExposure.dispatch_id == dispatch.id,
                )
            )
        )
        if actuals is not None and (
            set(actuals) != {e.account_id for e in exposures}
            or any(type(v) is not int or v < 0 for v in actuals.values())
        ):
            raise BudgetError("Actual usage must cover exactly the dispatch accounts")
        values = {
            e.account_id: e.maximum if actuals is None else actuals[e.account_id] for e in exposures
        }
        if any(values[e.account_id] > e.maximum for e in exposures):
            raise BudgetError("Actual usage exceeds reserved maximum")
        if dispatch.state == "settled":
            if any(e.actual != values[e.account_id] for e in exposures):
                raise Conflict("Dispatch already settled with different usage")
            return
        accounts = self.accounts(db, [e.account_id for e in exposures])
        for exposure in exposures:
            amount = values[exposure.account_id]
            allocation = db.get(Allocation, (dispatch.reservation_id, exposure.account_id))
            assert allocation is not None
            allocation.consumed += amount
            accounts[exposure.account_id].reserved -= amount
            accounts[exposure.account_id].spent += amount
            exposure.actual = amount
            db.add(
                LedgerEvent(
                    reservation_id=dispatch.reservation_id,
                    account_id=exposure.account_id,
                    event_key=f"consume:{dispatch.id}",
                    kind="consume",
                    amount=amount,
                )
            )
        dispatch.state = "settled"
        db.flush()

    def finish(self, reservation_id: uuid.UUID) -> None:
        with self.sessions.begin() as db:
            reservation = self.locked_reservation(db, reservation_id)
            if reservation.state == "settled":
                return
            allocations = list(
                db.scalars(
                    select(Allocation).where(
                        Allocation.reservation_id == reservation_id,
                    )
                )
            )
            # Acquire the full account set once in stable order, including pending exposures.
            accounts = self.accounts(db, [a.account_id for a in allocations])
            for dispatch in db.scalars(
                select(Dispatch).where(
                    Dispatch.reservation_id == reservation_id,
                    Dispatch.state == "dispatched",
                )
            ):
                self._settle(db, dispatch, None)
            for allocation in allocations:
                remainder = allocation.amount - allocation.consumed
                accounts[allocation.account_id].reserved -= remainder
                db.add(
                    LedgerEvent(
                        reservation_id=reservation_id,
                        account_id=allocation.account_id,
                        event_key="release",
                        kind="release",
                        amount=remainder,
                    )
                )
            reservation.state = "settled"

    def reconcile_expired(self) -> int:
        with self.sessions() as db:
            ids = list(
                db.scalars(
                    select(Reservation.id).where(
                        Reservation.state == "open",
                        Reservation.lease_expires_at <= datetime.now(UTC),
                    )
                )
            )
        for reservation_id in ids:
            self.finish(reservation_id)
        return len(ids)
