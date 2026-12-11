import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.db import SessionLocal
from app.models import Fine, Scooter, Wallet, WalletTransaction
from tests.conftest import auth_headers
from tests.integration.test_rides import _setup_tariff_and_zones

WALLET_URL = "/api/v1/wallet"
FINES_URL = "/api/v1/fines"
RIDES_URL = "/api/v1/rides"
PARKING_POINT = {"lat": 43.21, "lng": 76.85}  # inside PARKING, outside NO_PARKING (see test_rides polygons)
NO_PARKING_POINT = {"lat": 43.24, "lng": 76.89}  # inside the NO_PARKING polygon


def _topup(client, headers, amount: str, key: str | None = None):
    hdrs = {**headers, "Idempotency-Key": key} if key else headers
    return client.post(f"{WALLET_URL}/topup", json={"amount": amount}, headers=hdrs)


def _balance(client, headers) -> Decimal:
    r = client.get(WALLET_URL, headers=headers)
    assert r.status_code == 200, r.text
    return Decimal(r.json()["balance"])


def _assert_ledger_consistent(db) -> None:
    """Invariant: every wallet's cached balance equals the sum of its ledger rows."""
    db.expire_all()
    for wallet in db.scalars(select(Wallet)).all():
        total = db.scalar(
            select(func.coalesce(func.sum(WalletTransaction.amount), 0)).where(WalletTransaction.wallet_id == wallet.id)
        )
        assert wallet.balance == total, f"wallet {wallet.id}: balance {wallet.balance} != ledger {total}"


def _finished_ride(client, headers, scooter) -> dict:
    start = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(scooter.id)}, headers=headers)
    assert start.status_code == 201, start.text
    end = client.post(f"{RIDES_URL}/{start.json()['id']}/end", json=PARKING_POINT, headers=headers)
    assert end.status_code == 200, end.text
    return end.json()


# --------------------------------------------------------------------------- wallet


def test_wallet_created_lazily_with_zero_balance(client, user_headers):
    r = client.get(WALLET_URL, headers=user_headers)
    assert r.status_code == 200
    assert r.json()["balance"] == "0.00" and r.json()["currency"] == "KZT"
    assert client.get(WALLET_URL, headers=user_headers).json()["id"] == r.json()["id"]
    assert client.get(WALLET_URL).status_code == 401


def test_topup_is_idempotent_and_validated(client, user_headers, db):
    first = _topup(client, user_headers, "1500.00", key="topup-1")
    assert first.status_code == 201, first.text
    assert first.json()["wallet"]["balance"] == "1500.00"
    assert first.json()["transaction"]["type"] == "TOPUP"
    assert first.json()["transaction"]["balance_after"] == "1500.00"

    replay = _topup(client, user_headers, "1500.00", key="topup-1")
    assert replay.status_code == 201
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert replay.json() == first.json()
    assert _balance(client, user_headers) == Decimal("1500.00")

    reused = _topup(client, user_headers, "99.00", key="topup-1")
    assert reused.status_code == 422 and reused.json()["error"]["code"] == "idempotency_key_reused"

    assert _topup(client, user_headers, "0").status_code == 422
    assert _topup(client, user_headers, "-5.00").status_code == 422
    assert _topup(client, user_headers, "1.005").status_code == 422  # more than 2 decimal places

    too_much = _topup(client, user_headers, "499000.00")
    assert too_much.status_code == 409 and too_much.json()["error"]["code"] == "wallet_limit_exceeded"

    txs = client.get(f"{WALLET_URL}/transactions", headers=user_headers).json()
    assert len(txs) == 1
    _assert_ledger_consistent(db)


def test_ride_end_debits_wallet(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    _topup(client, user_headers, "1000.00")
    ride = _finished_ride(client, user_headers, make_scooter())

    price = Decimal(ride["price_total"])
    assert price > 0
    assert _balance(client, user_headers) == Decimal("1000.00") - price

    txs = client.get(f"{WALLET_URL}/transactions", params={"type": "RIDE_PAYMENT"}, headers=user_headers).json()
    assert len(txs) == 1
    assert txs[0]["ride_id"] == ride["id"]
    assert Decimal(txs[0]["amount"]) == -price
    _assert_ledger_consistent(db)


def test_negative_balance_blocks_next_ride_until_topup(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    ride = _finished_ride(client, user_headers, make_scooter())  # no money: the ride is still charged -> debt
    assert _balance(client, user_headers) == -Decimal(ride["price_total"])

    sc2 = make_scooter()
    blocked = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc2.id)}, headers=user_headers)
    assert blocked.status_code == 402 and blocked.json()["error"]["code"] == "wallet_negative_balance"
    db.expire_all()
    assert db.get(Scooter, sc2.id).status == "AVAILABLE"  # nothing changed

    _topup(client, user_headers, "500.00")
    assert client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc2.id)}, headers=user_headers).status_code == 201


def test_admin_ending_ride_charges_the_rider(client, admin_headers, user_headers, make_scooter):
    _setup_tariff_and_zones(client, admin_headers)
    _topup(client, user_headers, "1000.00")
    sc = make_scooter()
    ride_id = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc.id)}, headers=user_headers).json()["id"]
    end = client.post(f"{RIDES_URL}/{ride_id}/end", json=PARKING_POINT, headers=admin_headers)
    assert end.status_code == 200
    assert _balance(client, user_headers) == Decimal("1000.00") - Decimal(end.json()["price_total"])
    assert _balance(client, admin_headers) == Decimal("0.00")


def test_concurrent_topups_are_all_applied(client, user_headers, db):
    n = 10
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return _topup(client, user_headers, "100.00", key=f"parallel-{i}").status_code

    with ThreadPoolExecutor(max_workers=n) as pool:
        codes = list(pool.map(attempt, range(n)))

    assert codes == [201] * n
    assert _balance(client, user_headers) == Decimal("1000.00")
    balances_after = sorted(
        Decimal(t["balance_after"]) for t in client.get(f"{WALLET_URL}/transactions", headers=user_headers).json()
    )
    assert balances_after == [Decimal(100 * i) for i in range(1, n + 1)]  # strictly serialized, no lost update
    _assert_ledger_consistent(db)


def test_concurrent_topups_with_same_key_credit_once(client, user_headers, db):
    n = 8
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return _topup(client, user_headers, "250.00", key="same-key").status_code

    with ThreadPoolExecutor(max_workers=n) as pool:
        codes = list(pool.map(attempt, range(n)))

    assert codes == [201] * n
    assert _balance(client, user_headers) == Decimal("250.00")
    assert db.scalar(select(func.count()).select_from(WalletTransaction)) == 1


def test_concurrent_ride_end_same_key_debits_once(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    _topup(client, user_headers, "1000.00")
    sc = make_scooter()
    ride_id = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc.id)}, headers=user_headers).json()["id"]
    hdrs = {**user_headers, "Idempotency-Key": "end-wallet-key"}
    barrier = threading.Barrier(6)

    def attempt(_):
        barrier.wait()
        return client.post(f"{RIDES_URL}/{ride_id}/end", json=PARKING_POINT, headers=hdrs).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(attempt, range(6))) == [200] * 6

    count = db.scalar(
        select(func.count()).select_from(WalletTransaction).where(WalletTransaction.ride_id == uuid.UUID(ride_id))
    )
    assert count == 1
    _assert_ledger_consistent(db)


def test_ledger_is_append_only(client, user_headers):
    _topup(client, user_headers, "100.00")
    for stmt in ("UPDATE wallet_transactions SET amount = 1000000", "DELETE FROM wallet_transactions"):
        with SessionLocal() as s:
            with pytest.raises(DBAPIError, match="append-only"):
                s.execute(text(stmt))
            s.rollback()
    assert _balance(client, user_headers) == Decimal("100.00")


# --------------------------------------------------------------------------- fines


def test_fine_lifecycle_charge_and_refund(client, admin_headers, make_user, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    rider = make_user()
    rider_headers = auth_headers(client, rider)
    _topup(client, rider_headers, "5000.00")
    ride = _finished_ride(client, rider_headers, make_scooter())
    after_ride = _balance(client, rider_headers)

    # Only admins issue fines
    body = {"ride_id": ride["id"], **NO_PARKING_POINT}
    assert client.post(FINES_URL, json=body, headers=rider_headers).status_code == 403

    r = client.post(FINES_URL, json=body, headers={**admin_headers, "Idempotency-Key": "fine-1"})
    assert r.status_code == 201, r.text
    fine = r.json()
    assert fine["status"] == "CHARGED" and fine["amount"] == "2000.00" and fine["user_id"] == str(rider.id)
    assert fine["zone_id"] is not None and "NO_PARKING" in fine["reason"]
    assert _balance(client, rider_headers) == after_ride - Decimal("2000.00")

    # Retry with the same key replays; a second fine for the same ride is rejected
    replay = client.post(FINES_URL, json=body, headers={**admin_headers, "Idempotency-Key": "fine-1"})
    assert replay.status_code == 201 and replay.json()["id"] == fine["id"]
    dup = client.post(FINES_URL, json=body, headers=admin_headers)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "fine_already_issued"

    # The rider sees the fine; another user does not
    assert [f["id"] for f in client.get(FINES_URL, headers=rider_headers).json()] == [fine["id"]]
    other_headers = auth_headers(client, make_user())
    assert client.get(FINES_URL, headers=other_headers).json() == []
    assert client.get(f"{FINES_URL}/{fine['id']}", headers=other_headers).status_code == 404
    assert client.get(FINES_URL, params={"user_id": str(rider.id)}, headers=admin_headers).json()[0]["id"] == fine["id"]

    # Cancel -> refund as a new ledger row; the FINE row stays
    assert client.post(f"{FINES_URL}/{fine['id']}/cancel", headers=rider_headers).status_code == 403
    c = client.post(f"{FINES_URL}/{fine['id']}/cancel", headers=admin_headers)
    assert c.status_code == 200 and c.json()["status"] == "CANCELLED" and c.json()["cancelled_at"]
    assert _balance(client, rider_headers) == after_ride
    again = client.post(f"{FINES_URL}/{fine['id']}/cancel", headers=admin_headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "fine_not_charged"

    types = [t["type"] for t in client.get(f"{WALLET_URL}/transactions", headers=rider_headers).json()]
    assert sorted(types) == ["FINE", "FINE_REFUND", "RIDE_PAYMENT", "TOPUP"]
    _assert_ledger_consistent(db)

    # After a cancellation the ride can be fined again (partial unique index covers CHARGED only)
    assert client.post(FINES_URL, json={**body, "amount": "500.00"}, headers=admin_headers).status_code == 201


def test_fine_uses_scooter_position_by_default(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    sc = make_scooter()
    ride = _finished_ride(client, user_headers, sc)

    # Scooter still where the ride ended (PARKING) -> no fine
    r = client.post(FINES_URL, json={"ride_id": ride["id"]}, headers=admin_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_in_no_parking_zone"

    # Telemetry later reports it inside the NO_PARKING zone
    scooter = db.get(Scooter, sc.id)
    scooter.lat, scooter.lng = NO_PARKING_POINT["lat"], NO_PARKING_POINT["lng"]
    db.commit()
    r = client.post(FINES_URL, json={"ride_id": ride["id"], "amount": "750.50"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    assert (r.json()["lat"], r.json()["lng"]) == (NO_PARKING_POINT["lat"], NO_PARKING_POINT["lng"])
    assert _balance(client, user_headers) == -Decimal(ride["price_total"]) - Decimal("750.50")


def test_fine_rules(client, admin_headers, make_user, make_scooter):
    _setup_tariff_and_zones(client, admin_headers)
    h1 = auth_headers(client, make_user())
    h2 = auth_headers(client, make_user())
    sc = make_scooter()

    assert client.post(FINES_URL, json={"ride_id": str(uuid.uuid4()), **NO_PARKING_POINT}, headers=admin_headers).status_code == 404

    # Active ride cannot be fined
    ride_id = client.post(f"{RIDES_URL}/start", json={"scooter_id": str(sc.id)}, headers=h1).json()["id"]
    r = client.post(FINES_URL, json={"ride_id": ride_id, **NO_PARKING_POINT}, headers=admin_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ride_not_finished"
    client.post(f"{RIDES_URL}/{ride_id}/end", json=PARKING_POINT, headers=h1)

    # Someone else rode the scooter afterwards -> first rider is not responsible
    _topup(client, h2, "1000.00")
    _finished_ride(client, h2, sc)
    r = client.post(FINES_URL, json={"ride_id": ride_id, **NO_PARKING_POINT}, headers=admin_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scooter_ridden_since"

    assert client.post(FINES_URL, json={"ride_id": ride_id, "amount": "0"}, headers=admin_headers).status_code == 422


def test_concurrent_fines_for_same_ride_only_one_charged(client, admin_headers, user_headers, make_scooter, db):
    _setup_tariff_and_zones(client, admin_headers)
    ride = _finished_ride(client, user_headers, make_scooter())
    n = 6
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return client.post(FINES_URL, json={"ride_id": ride["id"], **NO_PARKING_POINT}, headers=admin_headers).status_code

    with ThreadPoolExecutor(max_workers=n) as pool:
        codes = list(pool.map(attempt, range(n)))

    assert codes.count(201) == 1 and codes.count(409) == n - 1
    assert db.scalar(select(func.count()).select_from(Fine)) == 1
    _assert_ledger_consistent(db)
