import uuid
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.budgets import BudgetError, Budgets, Conflict
from app.db import create_database
from app.models import BudgetAccount, LedgerEvent, Principal, Reservation

pytestmark = pytest.mark.integration


@pytest.fixture
def setup_budget(db):
    now = datetime.now(UTC)
    with db.begin() as connection:
        owner = Principal(expires_at=now + timedelta(days=30))
        connection.add(owner)
        accounts = [
            BudgetAccount(
                scope=scope,
                owner_key="global",
                unit="usd_micro",
                cap=100,
                period_start=now - timedelta(hours=1),
                period_end=now + timedelta(days=1),
            )
            for scope in ("global_day", "global_month")
        ]
        connection.add_all(accounts)
        connection.flush()
    return Budgets(db), owner.id, [a.id for a in accounts]


def reserve(setup_budget, key="test", amount=40):
    service, owner, ids = setup_budget
    return service.reserve(
        owner,
        key,
        {i: amount for i in ids},
        "test-pricing-v1",
        datetime.now(UTC) + timedelta(minutes=2),
    )


def totals(db):
    with db() as connection:
        return [(a.spent, a.reserved) for a in connection.scalars(select(BudgetAccount))]


def test_twenty_concurrent_reservations(db, setup_budget):
    def attempt(n):
        try:
            return reserve(setup_budget, str(n), 10)
        except BudgetError:
            return None

    with ThreadPoolExecutor(max_workers=20) as executor:
        results = list(executor.map(attempt, range(20)))
    assert sum(r is not None for r in results) == 10
    assert totals(db) == [(0, 100), (0, 100)]


def test_same_key_concurrently_and_payload_conflict(db, setup_budget):
    with ThreadPoolExecutor(max_workers=20) as executor:
        ids = list(executor.map(lambda _: reserve(setup_budget), range(20)))
    assert len(set(ids)) == 1
    assert totals(db) == [(0, 40), (0, 40)]
    with pytest.raises(Conflict):
        reserve(setup_budget, amount=41)
    with db() as connection:
        assert connection.scalar(select(func.count()).select_from(LedgerEvent)) == 2


def test_atomic_all_scopes_or_none(db, setup_budget):
    service, owner, ids = setup_budget
    with db.begin() as connection:
        connection.get(BudgetAccount, ids[1]).cap = 10
    with pytest.raises(BudgetError):
        reserve(setup_budget)
    assert totals(db) == [(0, 0), (0, 0)]
    with db() as connection:
        assert connection.scalar(select(func.count()).select_from(Reservation)) == 0


def test_settle_release_and_replay(db, setup_budget):
    service, _, ids = setup_budget
    reservation = reserve(setup_budget)
    dispatch = service.dispatch(reservation, "fake-call", {i: 30 for i in ids})
    assert service.dispatch(reservation, "fake-call", {i: 30 for i in ids}) == dispatch
    service.settle_dispatch(dispatch, {i: 12 for i in ids})
    service.settle_dispatch(dispatch, {i: 12 for i in ids})
    assert totals(db) == [(12, 28), (12, 28)]
    service.finish(reservation)
    service.finish(reservation)
    assert totals(db) == [(12, 0), (12, 0)]
    with pytest.raises(Conflict):
        service.settle_dispatch(dispatch, {i: 13 for i in ids})
    with db() as connection:
        assert connection.scalar(select(func.count()).select_from(LedgerEvent)) == 6


def test_crash_reconciliation_charges_only_dispatched_exposure(db, setup_budget):
    service, _, ids = setup_budget
    reservation = reserve(setup_budget)
    service.dispatch(reservation, "timeout-or-crash", {i: 25 for i in ids})
    with db.begin() as connection:
        connection.get(Reservation, reservation).lease_expires_at = datetime.now(UTC) - timedelta(
            seconds=1
        )
    # A new service instance simulates process restart; no in-memory accounting is used.
    restarted = Budgets(db)
    assert restarted.reconcile_expired() == 1
    assert restarted.reconcile_expired() == 0
    assert totals(db) == [(25, 0), (25, 0)]


def test_dispatch_bounds_invalid_usage_and_zero_usage(db, setup_budget):
    service, _, ids = setup_budget
    reservation = reserve(setup_budget)
    dispatch = service.dispatch(reservation, "first", {i: 30 for i in ids})
    with pytest.raises(BudgetError):
        service.dispatch(reservation, "second", {i: 20 for i in ids})
    with pytest.raises(BudgetError):
        service.settle_dispatch(dispatch, {i: 31 for i in ids})
    with pytest.raises(BudgetError):
        service.settle_dispatch(dispatch, {ids[0]: 1})
    assert totals(db) == [(0, 40), (0, 40)]
    service.settle_dispatch(dispatch, {i: 0 for i in ids})
    service.finish(reservation)
    assert totals(db) == [(0, 0), (0, 0)]


def test_period_rollover_keeps_original_accounts(db, setup_budget):
    service, owner, ids = setup_budget
    reservation = reserve(setup_budget)
    dispatch = service.dispatch(reservation, "before-midnight", {i: 20 for i in ids})
    with db.begin() as connection:
        for account_id in ids:
            account = connection.get(BudgetAccount, account_id)
            account.period_start = datetime.now(UTC) - timedelta(days=2)
            account.period_end = datetime.now(UTC) - timedelta(days=1)
    service.settle_dispatch(dispatch, {i: 15 for i in ids})
    service.finish(reservation)
    assert totals(db) == [(15, 0), (15, 0)]
    with pytest.raises(BudgetError):
        reserve(setup_budget, key="new-period")
    now = datetime.now(UTC)
    with db.begin() as connection:
        fresh = BudgetAccount(
            scope="global_day",
            owner_key="global",
            unit="usd_micro",
            cap=100,
            period_start=now,
            period_end=now + timedelta(days=1),
        )
        connection.add(fresh)
        connection.flush()
    service.reserve(owner, "fresh-period", {fresh.id: 50}, "v1", now + timedelta(minutes=1))
    with db() as connection:
        assert connection.get(BudgetAccount, fresh.id).reserved == 50


def test_multi_unit_and_unknown_account(db, setup_budget):
    service, owner, ids = setup_budget
    now = datetime.now(UTC)
    with db.begin() as connection:
        credit = BudgetAccount(
            scope="provider_day",
            owner_key="fake-provider",
            unit="credit",
            cap=3,
            period_start=now - timedelta(hours=1),
            period_end=now + timedelta(days=1),
        )
        connection.add(credit)
        connection.flush()
    amounts = {ids[0]: 20, ids[1]: 20, credit.id: 2}
    reservation = service.reserve(owner, "units", amounts, "v1", now + timedelta(minutes=1))
    service.dispatch(reservation, "fake", amounts)
    service.finish(reservation)
    with db() as connection:
        assert connection.get(BudgetAccount, credit.id).spent == 2
    with pytest.raises(BudgetError):
        service.reserve(owner, "unknown", {uuid.uuid4(): 1}, "v1", now + timedelta(minutes=1))


@pytest.mark.parametrize("amount", [0, -1, True, 1.5])
def test_invalid_amounts(setup_budget, amount):
    with pytest.raises(BudgetError):
        reserve(setup_budget, amount=amount)


def _process_reserve(arguments):
    url, owner, ids, key = arguments
    engine, factory = create_database(url)
    try:
        try:
            Budgets(factory).reserve(
                owner,
                str(key),
                {i: 10 for i in ids},
                "v1",
                datetime.now(UTC) + timedelta(minutes=2),
            )
            return True
        except BudgetError:
            return False
    finally:
        engine.dispose()


def test_limits_shared_across_processes(db, setup_budget):
    _, owner, ids = setup_budget
    url = db.kw["bind"].url.render_as_string(hide_password=False)
    with ProcessPoolExecutor(max_workers=2) as executor:
        accepted = list(executor.map(_process_reserve, [(url, owner, ids, n) for n in range(20)]))
    assert sum(accepted) == 10
    assert totals(db) == [(0, 100), (0, 100)]


def test_finish_without_dispatch_releases_all(db, setup_budget):
    service, _, _ = setup_budget
    reservation = reserve(setup_budget)
    service.finish(reservation)
    assert totals(db) == [(0, 0), (0, 0)]


def test_concurrent_dispatch_settlement(db, setup_budget):
    service, _, ids = setup_budget
    reservation = reserve(setup_budget)
    dispatch = service.dispatch(reservation, "once", {i: 30 for i in ids})
    with ThreadPoolExecutor(max_workers=10) as executor:
        list(
            executor.map(
                lambda _: service.settle_dispatch(dispatch, {i: 15 for i in ids}), range(10)
            )
        )
    service.finish(reservation)
    assert totals(db) == [(15, 0), (15, 0)]
