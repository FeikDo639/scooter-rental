"""Regression: cancel_reservation used to lock reservation -> scooter while start_ride / create_reservation lock
scooter -> reservation. Under load (docs/benchmarks, run 2) PostgreSQL aborted one of them with a deadlock -> 500."""

import threading
from concurrent.futures import ThreadPoolExecutor

from tests.conftest import auth_headers
from tests.integration.test_rides import _setup_tariff_and_zones


def test_cancel_and_foreign_start_on_same_scooter_never_deadlock(client, admin_headers, make_user, make_scooter):
    _setup_tariff_and_zones(client, admin_headers)
    holder = auth_headers(client, make_user())
    rounds = 30

    for _ in range(rounds):
        sc = make_scooter()
        res = client.post("/api/v1/reservations", json={"scooter_id": str(sc.id)}, headers=holder)
        assert res.status_code == 201, res.text
        rider = auth_headers(client, make_user())
        barrier = threading.Barrier(2)

        def cancel():
            barrier.wait()
            return client.post(f"/api/v1/reservations/{res.json()['id']}/cancel", headers=holder).status_code

        def start():
            barrier.wait()
            return client.post("/api/v1/rides/start", json={"scooter_id": str(sc.id)}, headers=rider).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cancel, f_start = pool.submit(cancel), pool.submit(start)
            cancel_code, start_code = f_cancel.result(), f_start.result()

        assert cancel_code == 200, cancel_code
        # The rider either lost the race (scooter still RESERVED -> 409) or started after the cancel (201).
        assert start_code in (201, 409), start_code
