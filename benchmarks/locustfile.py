"""Load / concurrency benchmark for the scooter rental API (run against nginx, i.e. both replicas).

Two user classes:
  * RiderUser  - registers once, then browses scooters, checks the wallet, tops up (idempotent),
                 reserves + cancels, and rides (start -> end in a PARKING zone).
  * DeviceUser - a scooter sending telemetry pings (the AP path: API -> Redis Stream).

Expected business conflicts (409 scooter_unavailable, active_ride_exists, ...) are a correct outcome under
contention and are counted as successes; anything else (5xx, timeouts, 4xx other than 409/402) is a failure.

See docs/benchmarks/README.md for the exact commands.
"""

import random
import uuid

from locust import HttpUser, between, events, task

PASSWORD = "bench-password-123"
PARKING_END = {"lat": 43.21, "lng": 76.85}  # inside the seeded "Almaty Center Parking", outside no-parking zones
DEVICE_KEY = "dev-device-key-change-me"
EXTRA_SCOOTERS = 200
SCOOTER_IDS: list[str] = []


@events.test_start.add_listener
def create_fleet(environment, **_):
    """Admin adds scooters so riders do not all fight over the 20 seeded ones."""
    import requests

    host = environment.host
    r = requests.post(
        f"{host}/api/v1/auth/login", json={"email": "admin@example.com", "password": "admin12345"}, timeout=30
    )
    r.raise_for_status()
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    rnd = random.Random(7)
    for _ in range(EXTRA_SCOOTERS):
        requests.post(
            f"{host}/api/v1/scooters",
            json={
                "serial_number": f"BENCH-{uuid.uuid4().hex[:10].upper()}",
                "model": "Bench Model",
                "battery_level": 100,
                "lat": round(43.215 + rnd.uniform(0, 0.05), 6),
                "lng": round(76.86 + rnd.uniform(0, 0.02), 6),
            },
            headers=h,
            timeout=30,
        )
    page = requests.get(f"{host}/api/v1/scooters", params={"limit": 100, "status": "AVAILABLE"}, headers=h, timeout=30)
    total = page.json()["total"]
    for offset in range(0, total, 100):
        items = requests.get(
            f"{host}/api/v1/scooters", params={"limit": 100, "offset": offset}, headers=h, timeout=30
        ).json()["items"]
        SCOOTER_IDS.extend(s["id"] for s in items)


def _ok(resp, allowed=(409, 402)):
    if resp.status_code < 400 or resp.status_code in allowed:
        resp.success()
    else:
        resp.failure(f"{resp.status_code}: {resp.text[:120]}")


class RiderUser(HttpUser):
    weight = 4
    wait_time = between(0.5, 1.5)

    def on_start(self):
        email = f"bench-{uuid.uuid4().hex[:12]}@example.com"
        self.client.post(
            "/api/v1/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Bench Rider"}
        )
        r = self.client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        self.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.client.post(
            "/api/v1/wallet/topup",
            json={"amount": "50000.00"},
            headers={**self.h, "Idempotency-Key": str(uuid.uuid4())},
            name="/api/v1/wallet/topup",
        )

    @task(10)
    def browse_scooters(self):
        with self.client.get(
            "/api/v1/scooters",
            params={"status": "AVAILABLE", "min_battery": 30, "limit": 20},
            headers=self.h,
            name="/api/v1/scooters?filters",
            catch_response=True,
        ) as r:
            _ok(r)

    @task(3)
    def wallet(self):
        with self.client.get("/api/v1/wallet", headers=self.h, catch_response=True) as r:
            _ok(r)

    @task(1)
    def topup_with_retry(self):
        """Same Idempotency-Key sent twice: the second call must be a replay, not a second credit."""
        key = str(uuid.uuid4())
        hdrs = {**self.h, "Idempotency-Key": key}
        for _ in range(2):
            with self.client.post(
                "/api/v1/wallet/topup",
                json={"amount": "100.00"},
                headers=hdrs,
                name="/api/v1/wallet/topup",
                catch_response=True,
            ) as r:
                _ok(r)

    @task(2)
    def reserve_and_cancel(self):
        sid = random.choice(SCOOTER_IDS)
        with self.client.post(
            "/api/v1/reservations",
            json={"scooter_id": sid},
            headers={**self.h, "Idempotency-Key": str(uuid.uuid4())},
            catch_response=True,
        ) as r:
            _ok(r)
            if r.status_code != 201:
                return
            res_id = r.json()["id"]
        with self.client.post(
            f"/api/v1/reservations/{res_id}/cancel",
            headers={**self.h, "Idempotency-Key": str(uuid.uuid4())},
            name="/api/v1/reservations/{id}/cancel",
            catch_response=True,
        ) as r:
            _ok(r)

    @task(3)
    def ride(self):
        sid = random.choice(SCOOTER_IDS)
        with self.client.post(
            "/api/v1/rides/start",
            json={"scooter_id": sid},
            headers={**self.h, "Idempotency-Key": str(uuid.uuid4())},
            catch_response=True,
        ) as r:
            _ok(r)
            if r.status_code != 201:
                return
            ride_id = r.json()["id"]
        with self.client.post(
            f"/api/v1/rides/{ride_id}/end",
            json=PARKING_END,
            headers={**self.h, "Idempotency-Key": str(uuid.uuid4())},
            name="/api/v1/rides/{id}/end",
            catch_response=True,
        ) as r:
            _ok(r)


class DeviceUser(HttpUser):
    weight = 1
    wait_time = between(0.05, 0.2)

    @task
    def ping(self):
        sid = random.choice(SCOOTER_IDS)
        with self.client.post(
            "/api/v1/telemetry",
            json={
                "scooter_id": sid,
                "lat": round(43.215 + random.uniform(0, 0.05), 6),
                "lng": round(76.86 + random.uniform(0, 0.02), 6),
                "battery_level": random.randint(40, 100),
                "speed_kmh": round(random.uniform(0, 25), 1),
            },
            headers={"X-Device-Key": DEVICE_KEY},
            catch_response=True,
        ) as r:
            _ok(r, allowed=())
