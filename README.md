# Scooter Rental — Distributed Backend (CSS4004 Final Project)

Backend for a shared scooter / e-scooter rental service: **reservations, rides, tariffication, geo-zones, telemetry**.
Lots of concurrent state changes on the same scooter → a good fit for row-level locking, idempotency keys,
background workers and a replicated multi-container topology.

> Stack: Python 3.12 · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · Redis 7 · nginx (load balancer) · Docker Compose · pytest

## Quick start (one command)

```bash
git clone <repo-url> && cd scooter-rental
docker compose up --build
```

What happens:
1. `postgres` and `redis` start and pass health checks.
2. `migrate` (one-shot job) runs `alembic upgrade head` + idempotent seed, then exits.
3. Two `api` replicas start only after migrations succeed.
4. `nginx` load-balances `http://localhost:8080` across the replicas (see `X-Instance` response header).

| URL | What |
|---|---|
| http://localhost:8080/docs | Swagger UI (OpenAPI) |
| http://localhost:8080/openapi.json | OpenAPI spec |
| http://localhost:8080/health/ready | Readiness: Postgres + Redis |

Seeded accounts (development only): `admin@example.com / admin12345` (admin), `rider@example.com / rider12345` (user).
20 scooters around Almaty (`SC-0001` … `SC-0020`).

### Run tests

```bash
docker compose --profile test run --rm --build tests
```

Runs unit + integration + concurrency tests against a separate `scooter_test` database and prints coverage.

### Try it with curl

```bash
TOKEN=$(curl -s -X POST localhost:8080/api/v1/auth/login -H 'content-type: application/json' \
  -d '{"email":"rider@example.com","password":"rider12345"}' | jq -r .access_token)

curl -s "localhost:8080/api/v1/scooters?status=AVAILABLE&min_battery=50" -H "Authorization: Bearer $TOKEN" | jq

curl -s -X POST localhost:8080/api/v1/reservations -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(uuidgen)" -H 'content-type: application/json' \
  -d '{"scooter_id":"<id from the list>"}' | jq
```

## Modules & ownership

| # | Module | Owner | Status |
|---|---|---|---|
| 1 | **Core platform**: Docker/compose/nginx, DB + migrations + seed, auth & RBAC, idempotency, scooters, reservations, scooter state machine | Ильяс | ✅done |
| 2 | **Rides & tariffication** (tariffs, rides, pricing, payments) | Сабыржан | ✅done |
| 3 | **Geo-zones** (parking / no-parking / slow zones, ride-end validation) | Сабыржан | ✅done |
| 4 | **Telemetry & workers** (device pings, Redis stream, reservation expiry worker, admin stats) | Даурен | ✅done |
| 5 | Optional 5th member: **Wallet / payments & fines** | Бейбарыс | ✅done |

Shared (everyone): diagrams (HLD/LLD/ERD), slide deck, load benchmark.

## API (implemented so far)

| Method | Path | Role | Notes |
|---|---|---|---|
| POST | `/api/v1/auth/register` | public | email + password validation |
| POST | `/api/v1/auth/login` | public | returns JWT |
| GET | `/api/v1/auth/me` | user | |
| GET | `/api/v1/scooters` | user | filters: `status`, `min_battery`, `model`, `limit`, `offset` |
| GET | `/api/v1/scooters/{id}` | user | |
| POST | `/api/v1/scooters` | admin | |
| PATCH | `/api/v1/scooters/{id}` | admin | |
| POST | `/api/v1/scooters/{id}/status` | admin | manual MAINTENANCE / OFFLINE / AVAILABLE |
| POST | `/api/v1/reservations` | user | **Idempotency-Key**, row lock, TTL 10 min |
| POST | `/api/v1/reservations/{id}/cancel` | owner/admin | **Idempotency-Key** |
| GET | `/api/v1/reservations` | user | own reservations, filter by `status` |
| GET | `/api/v1/reservations/{id}` | owner/admin | |
| GET | `/api/v1/wallet` | user | own wallet (created on first access) |
| POST | `/api/v1/wallet/topup` | user | **Idempotency-Key**, wallet row lock |
| GET | `/api/v1/wallet/transactions` | user | append-only ledger, filter by `type` |
| POST | `/api/v1/fines` | admin | **Idempotency-Key**, fine for a scooter left in a NO_PARKING zone |
| POST | `/api/v1/fines/{id}/cancel` | admin | **Idempotency-Key**, refund as a new ledger row |
| GET | `/api/v1/fines`, `/api/v1/fines/{id}` | owner/admin | |
| GET | `/health`, `/health/ready` | public | liveness / readiness |

Errors use one shape: `{"error": {"code": "scooter_unavailable", "message": "..."}}`.

## Project layout

```
app/
  api/          # routers (one file per module) + deps (auth, RBAC, Idempotency-Key header)
  core/         # config, db session, security (pbkdf2 + JWT), errors, redis
  models/       # SQLAlchemy models
  schemas/      # Pydantic request/response models (input validation)
  services/     # business logic: scooter_state (state machine), idempotency, reservation_service
alembic/        # migrations (0001 = core schema)
scripts/        # migrate.sh, seed.py, init-test-db.sql
tests/unit, tests/integration
docs/           # ARCHITECTURE.md (HLD, CAP/PACELC, ERD), TEAM_TASKS.md, AI_USE.md
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — HLD, CAP/PACELC, concurrency & idempotency design, ERD, sequence diagram
- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) — functional / measurable non-functional requirements, capacity estimation
- [docs/diagrams/](docs/diagrams/README.md) — HLD, ERD, LLD (class + sequence) as PNG/SVG for slides
- [docs/benchmarks/](docs/benchmarks/README.md) — load, concurrency and fault-injection results (Locust)
- [docs/test-reports/pytest.txt](docs/test-reports/pytest.txt) — full test run with coverage
- [docs/WALLET.md](docs/WALLET.md) — module 5: wallet ledger, ride debit, parking fines
- [docs/TEAM_TASKS.md](docs/TEAM_TASKS.md) — what is left and who does what
- [CONTRIBUTING.md](CONTRIBUTING.md) — branch / PR workflow
- [docs/AI_USE.md](docs/AI_USE.md) — AI-use statement
