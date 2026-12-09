# Telemetry, workers and admin stats (module 4)

## Idea

Scooters send pings (position, battery, speed) very often. The API must accept them fast and must not depend on
PostgreSQL speed or availability, so ingestion is split in two:

1. **API (fast path)**: validate the ping, append it to a Redis Stream and answer `202 Accepted`.
2. **Worker (slow path)**: a separate container reads the stream through a consumer group and writes PostgreSQL.

## Tables (migration 0004)

- `telemetry_events`: id (BIGSERIAL), event_id (UUID, **UNIQUE**), scooter_id, lat, lng, battery_level, speed_kmh,
  recorded_at (device time), received_at (server time). Index `(scooter_id, recorded_at DESC)` for "latest pings".
- `event_id` is not in the task text: it makes the worker's insert idempotent (see below).

## Endpoints

| Method | Path                                     | Who                                  | Notes                                                                            |
| ------ | ---------------------------------------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| POST   | `/api/v1/telemetry`                      | device (`X-Device-Key`) or admin JWT | validates, queues in Redis Stream `telemetry`, returns 202; 503 if Redis is down |
| GET    | `/api/v1/scooters/{id}/telemetry?limit=` | admin                                | newest first, limit 1..500 (default 50)                                          |
| GET    | `/api/v1/admin/stats`                    | admin                                | scooters by status, active rides, reservations today, revenue today              |

The device may send its own `event_id`: a retried request then carries the same id and is stored only once.
`recorded_at` must contain a timezone; if it is omitted the server time is used.

## Worker (`app/worker.py`, compose service `worker`, same image as the API)

- Reads the stream with `XREADGROUP` (group `telemetry-workers`); several workers share the load, each message goes
  to exactly one of them.
- **At-least-once + idempotent consumer = effectively exactly-once.** A message is `XACK`ed only after the PostgreSQL
  transaction committed. If the worker dies between commit and ack, the message stays pending and is re-delivered
  (`XAUTOCLAIM` after 30 s idle); the `UNIQUE event_id` (`INSERT ... ON CONFLICT DO NOTHING`) makes the re-processing
  a no-op, so there are no duplicates.
- **Out-of-order pings:** a ping with `recorded_at` older than `scooters.last_seen_at` is kept in the history but does
  not overwrite the scooter's position and battery.
- The scooter row is locked (`SELECT ... FOR UPDATE`) while it is updated, like in the reservation and ride flows.
- Unknown scooters and malformed messages are acknowledged and dropped (otherwise they would be re-delivered forever).

## Periodic jobs (every 30 s, inside the worker, `app/services/periodic_jobs.py`)

1. Overdue `ACTIVE` reservations: `SELECT ... FOR UPDATE SKIP LOCKED`, then `reservation_service.expire_if_overdue()`
   (reservation `EXPIRED`, scooter `RESERVED -> AVAILABLE`).
2. `AVAILABLE` scooters with battery below 10 % -> `MAINTENANCE`.
3. `AVAILABLE` scooters that reported before but sent nothing for 10 minutes -> `OFFLINE`.
   Scooter status changes only through `scooter_state.transition()`. `SKIP LOCKED` lets several workers run the jobs at
   the same time without waiting for each other or handling a row twice. Each job has its own transaction, so one failing
   job does not stop the others.

## CAP / PACELC view

Ingestion favours **availability and latency** (AP / PA-EL): pings are accepted while PostgreSQL is slow or down and
become visible in the history a moment later (eventual consistency). Business operations (reservations, rides) stay
strongly consistent through row locks. Redis runs with AOF (`appendonly yes`), so queued pings survive a Redis restart.

## Configuration

`TELEMETRY_API_KEY` (default `dev-device-key-change-me`, development only), `TELEMETRY_STREAM` (default `telemetry`),
`TELEMETRY_STREAM_MAXLEN` (default 100000). To change the key in Docker add `TELEMETRY_API_KEY` to `x-app-env`
in `docker-compose.yml`.

## Tests

`tests/integration/test_telemetry.py` (auth, validation, Redis failure), `test_telemetry_worker.py` (outcomes,
re-delivery after a crash, no duplicates), `test_periodic_jobs.py` (expiry, low battery, offline, `SKIP LOCKED`,
job isolation), `test_telemetry_read.py` (history, plus the full API -> worker -> history path),
`test_admin_stats.py`.

## Known limitations

- One shared device key for all scooters; there is no per-device key or rotation.
- No dead-letter queue: malformed messages are dropped.
- The stream is trimmed to about 100 000 entries; if the worker is down long enough, the oldest pings are lost.
- With the default AOF policy (fsync every second) a Redis crash can lose about one second of accepted pings.
- `OFFLINE` is not reverted automatically when pings resume; an admin sets the scooter back via
  `POST /api/v1/scooters/{id}/status`.
- "Today" in the stats is the current UTC day; revenue counts only `PAID` payments and is split by currency.
- The periodic job locks a reservation and then the scooter, while `create_reservation` locks the scooter and then a
  reservation. In a rare overlap PostgreSQL aborts one transaction as a deadlock victim; the worker retries on the
  next cycle, an API request would get a 500.
