# Team tasks — remaining ~60%

Module 1 (core platform) is **done**: infrastructure, auth/RBAC, idempotency, scooters, reservations, state machine,
tests (43 passing, ~96% coverage of current code). Everything below is open. Each member owns one module
**end-to-end** (migration → model → service → router → tests → docs/diagram) and must defend it orally.

Rules for every module (see CONTRIBUTING.md):
- own feature branch + PR reviewed by a teammate, commits from your own GitHub account;
- new tables → new Alembic migration `000N_<name>.py`, register models in `app/models/__init__.py`;
- scooter status changes only via `scooter_state.transition()` (under `SELECT ... FOR UPDATE`);
- mutating POSTs that a client may retry → `run_idempotent()` + `Idempotency-Key` header;
- integration tests in `tests/integration/test_<module>.py`, add new tables to `TABLES` in `tests/conftest.py`;
- register router in `app/main.py`.

---

## Module 2 — Rides & tariffication

**Tables:** `tariffs` (id, name, unlock_fee, per_minute, pause_per_minute, currency, is_active, valid_from),
`rides` (id, user_id, scooter_id, tariff_id, reservation_id NULL, status ACTIVE|FINISHED, started_at, ended_at,
start_lat/lng, end_lat/lng, distance_m, price_total), `payments` (id, ride_id UNIQUE, amount, status, created_at).

**Endpoints**
- `GET /api/v1/tariffs`, `POST/PATCH /api/v1/tariffs` (admin)
- `POST /api/v1/rides/start` `{scooter_id}` — idempotent. If the user has an ACTIVE reservation for this scooter →
  reservation `CONVERTED`, scooter `RESERVED → IN_RIDE`; otherwise `AVAILABLE → IN_RIDE`. One active ride per user
  (partial unique index like reservations).
- `POST /api/v1/rides/{id}/end` `{lat, lng}` — idempotent; computes price, creates payment, scooter `IN_RIDE → AVAILABLE`.
  Calls `zones.validate_ride_end(lat, lng)` from module 3 (use a stub until it is merged).
- `GET /api/v1/rides`, `GET /api/v1/rides/{id}`

**Business rules:** price = unlock_fee + ceil(minutes) × per_minute; store money as `NUMERIC(10,2)` (not float);
tariff snapshot on the ride so later tariff changes do not change old rides.

**Tests:** pricing unit tests (edge: 0 min, 59 s, 61 s); start/end integration; concurrent `end` with same key → one payment;
two users start the same scooter concurrently → one wins.

## Module 3 — Geo-zones

**Table:** `geo_zones` (id, name, type PARKING|NO_PARKING|SLOW|FORBIDDEN, polygon JSONB `[[lat,lng],...]`,
speed_limit_kmh NULL, min_lat/max_lat/min_lng/max_lng for bbox index, is_active).

**Endpoints:** `GET /api/v1/zones` (filter by type, bbox), `POST/PATCH/DELETE /api/v1/zones` (admin, validate polygon:
≥3 points, closed, coordinates in range), `GET /api/v1/zones/check?lat=&lng=` → which zones contain the point.

**Service:** `app/services/zones.py` with `point_in_polygon()` (ray casting — unit-test it well) and
`validate_ride_end(db, lat, lng)` → raises `AppError(409, "parking_not_allowed")` if the point is in NO_PARKING/FORBIDDEN or
not inside any PARKING zone. Optional: `scooters` list filter `zone_id`.

**Tests:** point-in-polygon edge cases (on edge, concave polygon), RBAC, validation.
Seed 3–5 zones in Almaty in `scripts/seed.py`.

## Module 4 — Telemetry & workers

**Table:** `telemetry_events` (id BIGSERIAL, scooter_id, lat, lng, battery_level, speed_kmh, recorded_at, received_at),
index `(scooter_id, recorded_at DESC)`.

**Endpoints**
- `POST /api/v1/telemetry` — from scooter device (auth: admin token or a simple per-device API key header).
  Push to Redis Stream `telemetry` (fast, AP path) and return 202.
- `GET /api/v1/scooters/{id}/telemetry?limit=` and `GET /api/v1/admin/stats` (scooters by status, active rides,
  reservations today, revenue today).

**Worker** (`app/worker.py`, new `worker` service in docker-compose using the same image):
1. Consume Redis stream with a consumer group (`XREADGROUP`, `XACK`) → insert `telemetry_events`, update
   `scooters.lat/lng/battery_level/last_seen_at`. Ignore out-of-order events (`recorded_at` older than `last_seen_at`).
2. Every 30 s: expire overdue reservations — `SELECT ... WHERE status='ACTIVE' AND expires_at < now() FOR UPDATE SKIP LOCKED`
   then `reservation_service.expire_if_overdue()` (already written).
3. Battery < 10 % and AVAILABLE → `MAINTENANCE`; no telemetry for 10 min → `OFFLINE`.

**Tests:** worker functions called directly; fault injection: restart worker mid-stream → unacked messages are re-delivered,
no duplicates (idempotent insert by event id).

## Optional Module 5 (5th member) — Wallet & fines

`wallets`, `wallet_transactions` (ledger, append-only), top-up endpoint (idempotent), ride payment debits wallet with
`SELECT ... FOR UPDATE` on wallet row, fines for parking in NO_PARKING zone.

---

## Shared deliverables (split evenly)
- [x] HLD / LLD (class + sequence) / ERD diagrams as images for slides (start from `docs/ARCHITECTURE.md` mermaid)
- [x] Requirements doc: ≥5 functional, ≥5 measurable non-functional, capacity estimation (users, RPS, storage)
- [x] Load / concurrency benchmark (e.g. `locust` or `k6`) with real results saved to `docs/benchmarks/`
- [ ] Slide deck 7–10 slides 16:9, repo link on slide 1
- [ ] Rehearse clean-clone boot: `git clone … && docker compose up --build`
