# Load, concurrency and fault-injection benchmark

All numbers below are real outputs of the runs in this folder (`*_stats.csv`, `*.html`, `*.txt`).
Run date: 2026-12-11, branch `feature/wallet-fines`.

## Setup

| Item | Value |
|---|---|
| Stack | `docker compose up` — nginx → 2 × API replica (uvicorn, 2 workers each) → PostgreSQL 16 + Redis 7, telemetry worker |
| Host | one Linux laptop (all containers, plus the load generator, on the same machine) |
| Tool | Locust 2.32.4, headless, in a `python:3.12-slim` container on the compose network, target `http://nginx` |
| Scenario | [`benchmarks/locustfile.py`](../../benchmarks/locustfile.py): 4/5 `RiderUser`, 1/5 `DeviceUser` |
| Fleet | 20 seeded + 200 scooters created by the admin at test start |

`RiderUser` (wait 0.5–1.5 s): register + login + top-up once, then browse scooters (weight 10), get wallet (3),
ride = start + end in a PARKING zone (3), reserve + cancel (2), top-up sent twice with the same `Idempotency-Key` (1).
`DeviceUser` (wait 0.05–0.2 s): `POST /telemetry`.

A business conflict (`409 scooter_unavailable`, `active_ride_exists`, ...) is a correct answer under contention and
counts as success; any 5xx, timeout or other 4xx counts as a failure.

Commands (from the repo root, stack running):

```bash
docker run --rm --network scooter-rental_default -v "$PWD":/work -w /work python:3.12-slim sh -c \
  'pip install -q locust==2.32.4 && locust -f benchmarks/locustfile.py --headless -H http://nginx \
   -u 50 -r 10 -t 120s --csv docs/benchmarks/run1_50users --html docs/benchmarks/run1_50users.html'
```

Runs 2–3 use `-u 200 -r 20 -t 120s`; run 4 uses `-u 50 -r 10 -t 90s` while containers are killed (see below).

## Results

| Run | Users | Requests | Failures | Throughput | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|---|---|
| 1 · baseline | 50 | 14 913 | **0** | 124 RPS | 8 ms | 30 ms | 45 ms | 95 ms |
| 2 · stress (before fix) | 200 | 51 021 | **1** (500, deadlock) | 426 RPS | 34 ms | 150 ms | 240 ms | 1 147 ms |
| 3 · stress (after fix) | 200 | 52 491 | **0** | 438 RPS | 25 ms | 130 ms | 240 ms | 505 ms |
| 4 · fault injection | 50 | 10 893 | **1** (502, see below) | 121 RPS | 7 ms | 25 ms | 41 ms | 2 047 ms |

Request totals are from the final console summary / HTML report; the `*_stats.csv` files are Locust's last periodic
snapshot and are a few seconds shorter.

Per endpoint, p95 (ms):

| Endpoint | Run 1 (50 users) | Run 3 (200 users) |
|---|---|---|
| `GET /scooters` (filters) | 23 | 130 |
| `POST /reservations` | 39 | 220 |
| `POST /reservations/{id}/cancel` | 35 | 210 |
| `POST /rides/start` | 44 | 220 |
| `POST /rides/{id}/end` (zones + payment + wallet) | 48 | 250 |
| `GET /wallet` | 19 | 130 |
| `POST /wallet/topup` | 30 | 160 |
| `POST /telemetry` (Redis only) | 12 | 74 |

Telemetry ingestion reached **250 pings/s** in run 3 with p95 74 ms and no failures.

## Bottleneck

`docker stats` during run 3 ([`run3_200users_docker_stats.txt`](run3_200users_docker_stats.txt)): each API replica
~110 % CPU, PostgreSQL ~59 %, worker ~69 %, Redis ~5 %, nginx ~8 %. During run 2 the API replicas reached ~210 %
(2 uvicorn workers each fully busy). **The bottleneck is Python CPU in the API replicas**, not the database or Redis:
latency grows from 30 ms to 130 ms p95 when the load is 3.5× higher, while PostgreSQL still has headroom.
The next scaling steps are more API replicas / uvicorn workers (the API is stateless), then PostgreSQL read replicas
for `GET /scooters`.

Login / register cost ~40–80 ms by design (PBKDF2-SHA256 with 120 000 iterations).

## Bug found by the benchmark: deadlock on reservation cancel (run 2)

One `POST /reservations/{id}/cancel` returned **500** in run 2. PostgreSQL log:

```
ERROR:  deadlock detected
Process A: SELECT ... FROM scooters WHERE scooters.id = $1 FOR UPDATE          -- cancel: had the reservation, wants the scooter
Process B: SELECT ... FROM reservations WHERE scooter_id = $1 AND status = $2 FOR UPDATE   -- start_ride: had the scooter, wants the reservation
```

`cancel_reservation` locked **reservation → scooter**, while `start_ride` / `create_reservation` of another user
lock **scooter → reservation**. Fix (`app/services/reservation_service.py`): cancel now locks the scooter first,
then the reservation, and re-checks the state under both locks. Regression test
`tests/integration/test_lock_order.py` reproduces `DeadlockDetected` on the old code and passes on the new one.
Run 3 (same load) has 0 failures and no deadlock in the PostgreSQL log.

Remaining inverted lock orders (rare, PostgreSQL aborts one transaction): the worker's expiry job, which retries on
its next 30 s cycle (documented in [TELEMETRY.md](../TELEMETRY.md)), and one user creating and cancelling at the same
moment while their reservation is already overdue. See ARCHITECTURE.md, section 6.5.

## Fault injection (run 4)

Timeline ([`run4_fault_injection_timeline.txt`](run4_fault_injection_timeline.txt)), 50 users during 90 s:

| t | Action |
|---|---|
| 30 s | `docker kill scooter-rental-api-1` (SIGKILL, no graceful shutdown) |
| 40 s | `docker kill scooter-rental-worker-1` |
| 50 s | `docker start scooter-rental-worker-1` |
| 60 s | `docker start scooter-rental-api-1` |

Results:

- **API replica down for 30 s → 1 failed request out of 10 893.** It was a `POST /telemetry` that was in flight
  on the killed replica: nginx answered `502` and, correctly, did **not** replay the POST on the other replica
  (nginx never retries non-idempotent methods by default). A client retry is safe because of `Idempotency-Key`
  (business POSTs) or `event_id` (telemetry).
- Max latency 2.0 s: requests that nginx sent to the dead replica's address waited for `proxy_connect_timeout 2s`,
  then were passed to the healthy replica (`proxy_next_upstream error timeout`), so they succeeded. After
  `max_fails=3` nginx stopped sending traffic to the dead replica for `fail_timeout=10s`.
- **Worker down for 10 s → no lost and no duplicate telemetry.** The API accepted 6 424 − 1 = 6 423 pings;
  `telemetry_events` contains exactly 6 423 rows with distinct `event_id` for the run window, and the consumer group
  has 0 pending messages afterwards. Pings queued in the Redis Stream while the worker was down were processed after
  the restart (AP path: eventual consistency).

## Data integrity after all runs

[`integrity_after_runs.txt`](integrity_after_runs.txt), SQL checks on the `scooter` database after runs 1–4
(6 437 rides, 9 033 ledger rows, 73 961 telemetry rows):

| Check | Result |
|---|---|
| finished paid rides without exactly one `RIDE_PAYMENT` | 0 |
| wallets with `balance <> SUM(ledger)` | 0 |
| scooters with > 1 ACTIVE reservation / > 1 ACTIVE ride | 0 / 0 |
| `IN_RIDE` scooters without an active ride, active rides on a non-`IN_RIDE` scooter | 0 / 0 |

(6 437 rides vs 6 433 payments: 4 rides were still in progress when the load stopped; they are `ACTIVE` and their
scooters are `IN_RIDE`.)

## Limitations of this benchmark

- Load generator and system share one laptop, so absolute numbers are lower than on separate machines; relative
  behaviour (bottleneck, failure modes) is what matters.
- Each run is 90–120 s; no soak test for memory leaks or table growth.
- PostgreSQL is a single instance; a database failover was not tested (it is a single point of failure, see
  ARCHITECTURE.md, CAP section).
