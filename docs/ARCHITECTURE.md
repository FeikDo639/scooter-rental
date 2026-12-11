# Architecture

## 1. High-Level Design (HLD)

```mermaid
flowchart LR
    client[Mobile app / curl / Swagger] -->|HTTP :8080| nginx[nginx<br/>load balancer]
    nginx --> api1[api replica 1<br/>FastAPI + uvicorn]
    nginx --> api2[api replica 2<br/>FastAPI + uvicorn]
    api1 & api2 --> pg[(PostgreSQL 16<br/>source of truth)]
    api1 & api2 --> redis[(Redis 7<br/>telemetry stream / cache)]
    migrate[migrate job<br/>alembic + seed] --> pg
    worker[worker<br/>TODO: telemetry module] -.-> pg
    worker -.-> redis
    scooter[Scooter IoT device] -.->|telemetry TODO| nginx
```

* API replicas are **stateless** (JWT auth, no sessions) → any replica can serve any request; scale with `deploy.replicas`.
* `migrate` runs once before the API starts (`depends_on: service_completed_successfully`), so two replicas never race on migrations.
* nginx retries a request on another replica only on connection error / 502 / 503 (`proxy_next_upstream`); combined with
  idempotency keys this makes client/proxy retries of POSTs safe.

## 2. CAP / PACELC

| Data | Choice | Why |
|---|---|---|
| Scooter status, reservations, rides, payments, wallets, fines | **CP** / PACELC **PC/EC** | Double-booking one scooter or double-charging a user is unacceptable. One PostgreSQL primary is the single source of truth; under a partition between API and DB requests fail (503) instead of answering with stale data. |
| Telemetry (GPS, battery), scooter map | **AP** / PACELC **PA/EL** | Location a few seconds old is fine; we prefer low latency and availability. Pings go through Redis and are applied asynchronously by a worker. |

Normal-case latency vs consistency (the "ELC" part): writes to scooter state use `SELECT ... FOR UPDATE` in a
READ COMMITTED transaction — we pay a small latency (lock wait) for strict per-scooter serialization.

**What happens if a replica restarts?** In-flight requests on that replica fail; their transactions roll back
(no partial state). nginx sends new requests to the healthy replica. A client that retries with the same
`Idempotency-Key` either gets the stored response (if the original committed) or executes it once (if it rolled back).

## 3. Concurrency control

Critical endpoint: `POST /api/v1/reservations`.

1. `SELECT ... FROM reservations WHERE user_id=? AND status='ACTIVE' FOR UPDATE` — one active reservation per user.
2. `SELECT ... FROM scooters WHERE id=? FOR UPDATE` — all requests for the **same scooter** are serialized; requests for different scooters run in parallel.
3. Check `status = AVAILABLE` and `battery_level >= 15`, transition to `RESERVED`, insert reservation, write `scooter_status_log`.
4. Defence in depth: partial unique indexes `uq_reservations_active_user` / `uq_reservations_active_scooter` (`WHERE status='ACTIVE'`) make a double booking impossible even if a future code path forgets the lock.

Proven by `tests/integration/test_reservations.py::test_concurrent_reservations_same_scooter_only_one_wins`
(10 threads, 10 users, 1 scooter → exactly 1 success, 9 × `scooter_unavailable`).

### Scooter state machine (`app/services/scooter_state.py`)

```mermaid
stateDiagram-v2
    [*] --> AVAILABLE
    AVAILABLE --> RESERVED: reserve
    AVAILABLE --> IN_RIDE: start ride (no reservation)
    AVAILABLE --> MAINTENANCE: admin / low battery
    AVAILABLE --> OFFLINE: no telemetry
    RESERVED --> AVAILABLE: cancel / expire
    RESERVED --> IN_RIDE: start ride
    IN_RIDE --> AVAILABLE: end ride
    IN_RIDE --> MAINTENANCE: end ride + fault
    MAINTENANCE --> AVAILABLE
    MAINTENANCE --> OFFLINE
    OFFLINE --> AVAILABLE
    OFFLINE --> MAINTENANCE
```

## 4. Idempotency (`app/services/idempotency.py`)

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API replica
    participant DB as PostgreSQL
    C->>A: POST /reservations, Idempotency-Key: K
    A->>DB: SELECT idempotency_keys WHERE user,key=K
    alt key exists
        DB-->>A: stored status + body
        A-->>C: same response (Idempotent-Replayed: true)
    else new key
        A->>DB: BEGIN; INSERT key K (ON CONFLICT DO NOTHING)
        Note over DB: a concurrent request with K blocks here<br/>on the unique index until we commit
        A->>DB: lock scooter, create reservation
        A->>DB: UPDATE key K SET response; COMMIT
        A-->>C: 201 Created
    end
```

* Key row and business change are in **one transaction** → either both exist or neither does.
* Same key + different body → `422 idempotency_key_reused`.
* Business error (e.g. 409) → transaction rolls back, key is not stored, client may retry later.
* Proven by `test_concurrent_retries_same_idempotency_key_execute_once` (8 parallel retries → handler runs once).

## 5. ERD (current — module 1)

```mermaid
erDiagram
    users ||--o{ reservations : makes
    users ||--o{ idempotency_keys : owns
    users ||--o{ scooter_status_log : "acts in"
    scooters ||--o{ reservations : "is held by"
    scooters ||--o{ scooter_status_log : has

    users {
        uuid id PK
        varchar email UK
        varchar password_hash
        varchar full_name
        varchar role "user|admin"
        bool is_active
        timestamptz created_at
    }
    scooters {
        uuid id PK
        varchar serial_number UK
        varchar model
        varchar status "CHECK state machine"
        int battery_level "0..100"
        float lat
        float lng
        timestamptz last_seen_at
    }
    reservations {
        uuid id PK
        uuid user_id FK
        uuid scooter_id FK
        varchar status "ACTIVE|CANCELLED|EXPIRED|CONVERTED"
        timestamptz expires_at
        timestamptz closed_at
    }
    scooter_status_log {
        uuid id PK
        uuid scooter_id FK
        varchar from_status
        varchar to_status
        varchar reason
        uuid actor_user_id FK
    }
    idempotency_keys {
        uuid id PK
        uuid user_id FK
        varchar key "UK(user_id,key)"
        varchar request_hash
        int status_code
        jsonb response_body
    }
```

Normalization: every non-key attribute depends only on the key (3NF); status history is a separate table instead of
repeating columns; enums are `VARCHAR + CHECK` (easier to extend in migrations than PG `ENUM`).

Indexes: `ix_scooters_status_battery` (map / list filter), `ix_reservations_status_expires` (expiry worker scan),
partial unique indexes for active reservations, `ix_status_log_scooter_created` (history per scooter).

**Teammates add**: `tariffs`, `rides`, `payments`, `geo_zones`, `telemetry_events` (see TEAM_TASKS.md), and module 5
`wallets`, `wallet_transactions` (append-only ledger), `fines` (see [WALLET.md](WALLET.md)) → 13 tables total.
