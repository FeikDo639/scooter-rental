# Architecture

## 1. High-Level Design (HLD)

![HLD](diagrams/hld.png)

```mermaid
flowchart LR
    client["Rider app / admin panel<br/>curl / Swagger UI"] -->|"HTTP :8080<br/>JWT"| nginx["nginx 1.27<br/>load balancer<br/>proxy_next_upstream"]
    device["Scooter IoT device"] -->|"POST /telemetry<br/>X-Device-Key"| nginx
    nginx --> api1["api replica 1<br/>FastAPI + uvicorn (2 workers)"]
    nginx --> api2["api replica 2<br/>FastAPI + uvicorn (2 workers)"]
    api1 & api2 -->|"SQL, row locks<br/>(CP path)"| pg[("PostgreSQL 16<br/>source of truth<br/>13 tables")]
    api1 & api2 -->|"XADD telemetry<br/>(AP path)"| redis[("Redis 7<br/>Stream 'telemetry'<br/>AOF on")]
    redis -->|"XREADGROUP / XACK"| worker["worker<br/>telemetry consumer +<br/>periodic jobs every 30 s"]
    worker -->|"insert pings, update scooters,<br/>expire reservations"| pg
    migrate["migrate (one-shot)<br/>alembic upgrade head + seed"] --> pg
    subgraph compose["docker compose (one network, named volumes pgdata / redisdata)"]
        nginx
        api1
        api2
        pg
        redis
        worker
        migrate
    end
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

## 5. ERD (13 tables, migrations 0001–0005)

![ERD](diagrams/erd.png)

```mermaid
erDiagram
    users ||--o{ reservations : makes
    users ||--o{ rides : takes
    users ||--o| wallets : owns
    users ||--o{ fines : "is fined"
    users ||--o{ idempotency_keys : sends
    users |o--o{ scooter_status_log : "acts in"
    scooters ||--o{ reservations : "is held by"
    scooters ||--o{ rides : "is used in"
    scooters ||--o{ scooter_status_log : has
    scooters ||--o{ telemetry_events : reports
    tariffs ||--o{ rides : prices
    reservations |o--o| rides : "converts to"
    rides ||--o| payments : "paid by"
    rides ||--o{ fines : "fined for"
    geo_zones |o--o{ fines : "violated in"
    wallets ||--o{ wallet_transactions : "ledger of"
    rides |o--o{ wallet_transactions : "charged in"
    fines |o--o{ wallet_transactions : "charged / refunded in"

    users {
        uuid id PK
        varchar email UK
        varchar password_hash "pbkdf2_sha256"
        varchar full_name
        varchar role "CHECK user|admin"
        bool is_active
        timestamptz created_at
    }
    scooters {
        uuid id PK
        varchar serial_number UK
        varchar model
        varchar status "CHECK 5 states"
        int battery_level "CHECK 0..100"
        float lat
        float lng
        timestamptz last_seen_at
    }
    scooter_status_log {
        uuid id PK
        uuid scooter_id FK
        varchar from_status
        varchar to_status
        varchar reason
        uuid actor_user_id FK "NULL"
        timestamptz created_at
    }
    reservations {
        uuid id PK
        uuid user_id FK
        uuid scooter_id FK
        varchar status "ACTIVE|CANCELLED|EXPIRED|CONVERTED"
        timestamptz expires_at
        timestamptz closed_at
    }
    idempotency_keys {
        uuid id PK
        uuid user_id FK
        varchar key "UK(user_id,key)"
        varchar request_hash "sha256"
        int status_code
        jsonb response_body
    }
    geo_zones {
        uuid id PK
        varchar name UK
        varchar type "PARKING|NO_PARKING|SLOW|FORBIDDEN"
        jsonb polygon
        int speed_limit_kmh "NULL"
        float min_lat "bbox index"
        float max_lat
        float min_lng
        float max_lng
        bool is_active
    }
    tariffs {
        uuid id PK
        varchar name UK
        numeric unlock_fee "10,2"
        numeric per_minute "10,2"
        numeric pause_per_minute "10,2"
        varchar currency
        bool is_active
        timestamptz valid_from
    }
    rides {
        uuid id PK
        uuid user_id FK
        uuid scooter_id FK
        uuid tariff_id FK
        uuid reservation_id FK "NULL"
        varchar status "ACTIVE|FINISHED"
        numeric unlock_fee_snapshot
        numeric per_minute_snapshot
        timestamptz started_at
        timestamptz ended_at
        float start_lat
        float end_lat
        int distance_m
        numeric price_total
    }
    payments {
        uuid id PK
        uuid ride_id FK,UK
        numeric amount
        varchar currency
        varchar status "PENDING|PAID|FAILED"
    }
    telemetry_events {
        bigint id PK "BIGSERIAL"
        uuid event_id UK "dedup"
        uuid scooter_id FK
        float lat
        float lng
        int battery_level
        float speed_kmh
        timestamptz recorded_at
        timestamptz received_at
    }
    wallets {
        uuid id PK
        uuid user_id FK,UK
        numeric balance "12,2 cached ledger sum"
        varchar currency
    }
    wallet_transactions {
        uuid id PK
        uuid wallet_id FK
        varchar type "TOPUP|RIDE_PAYMENT|FINE|FINE_REFUND"
        numeric amount "signed, CHECK sign by type"
        numeric balance_after
        uuid ride_id FK "NULL"
        uuid fine_id FK "NULL"
        timestamptz created_at
    }
    fines {
        uuid id PK
        uuid user_id FK
        uuid ride_id FK
        uuid zone_id FK "NULL"
        float lat
        float lng
        numeric amount
        varchar reason
        varchar status "CHARGED|CANCELLED"
        uuid issued_by FK
    }
```

Normalization: every non-key attribute depends only on the key (3NF); status history is a separate table instead of
repeating columns; enums are `VARCHAR + CHECK` (easier to extend in migrations than PG `ENUM`).

Indexes: `ix_scooters_status_battery` (map / list filter), `ix_reservations_status_expires` (expiry worker scan),
partial unique indexes for active reservations, `ix_status_log_scooter_created` (history per scooter).

Indexes added by modules 2–5: partial unique `uq_rides_active_user` / `uq_rides_active_scooter`, `ix_rides_user_started`,
`ix_geo_zones_active_bbox` (point lookup prefilter before ray casting), `ix_telemetry_scooter_recorded`
(`scooter_id, recorded_at DESC`), `UNIQUE telemetry_events.event_id` (idempotent consumer), `uq_fines_ride_charged`,
`uq_wallet_tx_ride_payment`, `uq_wallet_tx_fine_type`, `ix_wallet_tx_wallet_created`. `wallet_transactions` is
append-only (trigger). Money is `NUMERIC`, never float.

## 6. Low-Level Design (LLD)

### 6.1 Layers and service classes

Routers (`app/api`) validate input and check roles, mutating POSTs run inside `run_idempotent()`, services
(`app/services`) hold the business rules and all row locks, models (`app/models`) map tables.

![LLD classes](diagrams/lld-classes.png)

```mermaid
classDiagram
    direction LR
    class RidesRouter {
        <<api /api/v1/rides>>
        +start_ride(body, Idempotency-Key)
        +end_ride(id, body, Idempotency-Key)
        +list_my_rides()
        +get_ride(id)
    }
    class ReservationsRouter {
        <<api /api/v1/reservations>>
        +create(body, Idempotency-Key)
        +cancel(id, Idempotency-Key)
    }
    class WalletRouter {
        <<api /api/v1/wallet>>
        +get_wallet()
        +top_up(body, Idempotency-Key)
        +list_transactions()
    }
    class FinesRouter {
        <<api /api/v1/fines>>
        +issue_fine(body) admin
        +cancel_fine(id) admin
    }
    class TelemetryRouter {
        <<api /api/v1/telemetry>>
        +ingest(ping) 202
    }
    class Idempotency {
        <<service>>
        +run_idempotent(db, user_id, key, method, path, payload, handler)
        +request_fingerprint()
    }
    class ReservationService {
        <<service>>
        +create_reservation(db, user_id, scooter_id)
        +cancel_reservation(db, id, actor, is_admin)
        +expire_if_overdue(db, reservation) bool
    }
    class RideService {
        <<service>>
        +start_ride(db, user_id, scooter_id) Ride
        +end_ride(db, ride_id, actor, is_admin, lat, lng) Ride, Payment
        +calculate_price(start, end, unlock_fee, per_minute) Decimal
    }
    class ScooterState {
        <<service>>
        +can_transition(current, target) bool
        +transition(db, scooter, target, reason, actor)
    }
    class Zones {
        <<service>>
        +point_in_polygon(lat, lng, polygon) bool
        +zones_containing_point(db, lat, lng)
        +validate_ride_end(db, lat, lng)
    }
    class WalletService {
        <<service>>
        +lock_wallet(db, user_id) Wallet
        +top_up(db, user_id, amount, max)
        +charge_ride(db, user_id, ride_id, amount)
        +charge_fine() / refund_fine()
        +ensure_can_start_ride(db, user_id)
    }
    class FineService {
        <<service>>
        +issue_parking_fine(db, admin, ride_id, lat, lng, amount, reason) Fine
        +cancel_fine(db, fine_id) Fine
    }
    class TelemetryService {
        <<service>>
        +publish_event(ping) event_id
    }
    class Worker {
        <<process>>
        +consume_once(redis) XREADGROUP/XACK
        +run_periodic_jobs() every 30 s
    }
    class TelemetryProcessor {
        <<service>>
        +process_event(db, fields) str
    }
    class PeriodicJobs {
        <<service>>
        +expire_overdue_reservations(db)
        +flag_low_battery(db)
        +flag_silent_scooters(db)
    }

    RidesRouter --> RideService
    ReservationsRouter --> ReservationService
    WalletRouter --> WalletService
    FinesRouter --> FineService
    TelemetryRouter --> TelemetryService
    RideService --> ScooterState
    RideService --> Zones
    RideService --> WalletService
    RideService --> ReservationService
    ReservationService --> ScooterState
    FineService --> Zones
    FineService --> WalletService
    Worker --> TelemetryProcessor
    Worker --> PeriodicJobs
    PeriodicJobs --> ReservationService
    PeriodicJobs --> ScooterState
    note for Idempotency "Every mutating POST of Rides, Reservations,<br>Wallet and Fines routers runs inside run_idempotent()"
```

### 6.2 Domain model

![LLD domain](diagrams/lld-domain.png)

```mermaid
classDiagram
    direction TB
    class User {
        +UUID id
        +str email
        +Role role
        +bool is_active
    }
    class Scooter {
        +UUID id
        +str serial_number
        +ScooterStatus status
        +int battery_level
        +float lat, lng
        +datetime last_seen_at
    }
    class ScooterStatus {
        <<enumeration>>
        AVAILABLE
        RESERVED
        IN_RIDE
        MAINTENANCE
        OFFLINE
    }
    class Reservation {
        +UUID id
        +ReservationStatus status
        +datetime expires_at
    }
    class Tariff {
        +Decimal unlock_fee
        +Decimal per_minute
        +bool is_active
    }
    class Ride {
        +RideStatus status
        +Decimal unlock_fee_snapshot
        +Decimal per_minute_snapshot
        +Decimal price_total
        +int distance_m
    }
    class Payment {
        +Decimal amount
        +PaymentStatus status
    }
    class GeoZone {
        +ZoneType type
        +list polygon
        +bbox min/max lat/lng
    }
    class Wallet {
        +Decimal balance
        +str currency
    }
    class WalletTransaction {
        <<append-only>>
        +WalletTxType type
        +Decimal amount
        +Decimal balance_after
    }
    class Fine {
        +Decimal amount
        +FineStatus status
        +str reason
    }
    class TelemetryEvent {
        +UUID event_id
        +float lat, lng
        +int battery_level
        +datetime recorded_at
    }
    class IdempotencyKey {
        +str key
        +str request_hash
        +int status_code
        +json response_body
    }

    User "1" --> "0..*" Reservation
    User "1" --> "0..*" Ride
    User "1" --> "0..1" Wallet
    User "1" --> "0..*" IdempotencyKey
    Scooter "1" --> "0..*" Reservation
    Scooter "1" --> "0..*" Ride
    Scooter "1" --> "0..*" TelemetryEvent
    Scooter --> ScooterStatus
    Tariff "1" --> "0..*" Ride : snapshot copied
    Reservation "0..1" --> "0..1" Ride : CONVERTED
    Ride "1" --> "0..1" Payment
    Ride "1" --> "0..*" Fine
    GeoZone "0..1" --> "0..*" Fine
    Wallet "1" *-- "0..*" WalletTransaction
    Fine "0..1" --> "0..2" WalletTransaction : FINE / FINE_REFUND
    Ride "0..1" --> "0..1" WalletTransaction : RIDE_PAYMENT
```

### 6.3 Sequence: end a ride (idempotency + zones + payment + wallet in one transaction)

![Ride end sequence](diagrams/seq-ride-end.png)

```mermaid
sequenceDiagram
    autonumber
    participant C as Rider app
    participant N as nginx
    participant A as API replica
    participant DB as PostgreSQL
    C->>N: POST /rides/{id}/end {lat,lng}<br/>Idempotency-Key: K
    N->>A: forward (any replica)
    A->>DB: BEGIN, SELECT idempotency_keys (user, K)
    alt K already stored
        DB-->>A: stored 200 + body
        A-->>C: same response, Idempotent-Replayed: true
    else new key
        A->>DB: INSERT key K ON CONFLICT DO NOTHING
        Note over DB: a parallel retry with K waits here<br/>on the unique index
        A->>DB: SELECT ride FOR UPDATE
        A->>DB: zones containing (lat,lng): bbox index + ray casting
        alt not in PARKING / in NO_PARKING
            A->>DB: ROLLBACK (key is not stored)
            A-->>C: 409 parking_not_allowed
        else parking allowed
            A->>DB: SELECT scooter FOR UPDATE
            A->>A: price = unlock_fee + ceil(min) x per_minute (snapshot)
            A->>DB: UPDATE ride FINISHED, scooter IN_RIDE->AVAILABLE + status_log
            A->>DB: INSERT payment (ride_id UNIQUE)
            A->>DB: wallet INSERT ON CONFLICT + SELECT FOR UPDATE
            A->>DB: INSERT wallet_transactions RIDE_PAYMENT, UPDATE balance
            A->>DB: UPDATE key K SET response, COMMIT
            A-->>C: 200 ride + payment
        end
    end
```

### 6.4 Sequence: telemetry ingestion (AP path) and worker

![Telemetry sequence](diagrams/seq-telemetry.png)

```mermaid
sequenceDiagram
    autonumber
    participant D as Scooter device
    participant A as API replica
    participant R as Redis Stream
    participant W as worker
    participant DB as PostgreSQL
    D->>A: POST /telemetry (X-Device-Key, event_id)
    A->>A: validate (Pydantic)
    A->>R: XADD telemetry MAXLEN ~100000
    A-->>D: 202 Accepted (DB not touched)
    loop every 2 s block
        W->>R: XREADGROUP telemetry-workers
        R-->>W: batch of messages
        W->>DB: BEGIN, INSERT telemetry_events ON CONFLICT (event_id) DO NOTHING
        W->>DB: SELECT scooter FOR UPDATE
        alt recorded_at newer than last_seen_at
            W->>DB: UPDATE lat, lng, battery, last_seen_at
        else stale / out of order
            Note over W,DB: kept in history, scooter not overwritten
        end
        W->>DB: COMMIT
        W->>R: XACK (only after commit)
    end
    Note over W,R: crash between COMMIT and XACK -> message re-delivered<br/>(XAUTOCLAIM) -> UNIQUE event_id makes it a no-op
```

### 6.5 Lock order

| Flow | Rows locked, in order |
|---|---|
| `create_reservation` | the user's own ACTIVE reservation → scooter → reservation held on that scooter |
| `cancel_reservation` | scooter → reservation |
| `start_ride` | the user's ACTIVE ride → scooter → reservation (own or held on that scooter) |
| `end_ride` | ride → scooter → wallet |
| fine issue / cancel | ride → wallet / fine → wallet |
| top-up | wallet |
| worker expiry job | reservation (`SKIP LOCKED`) → scooter |

Between different users the rule is **scooter before the reservation held on it**. `cancel_reservation` used to lock
reservation → scooter and deadlocked with a parallel `start_ride` of another user under load; it now locks the
scooter first (see [benchmarks](benchmarks/README.md), regression test `test_lock_order.py`). Two orders remain
inverted and can still deadlock in rare overlaps, in which case PostgreSQL aborts one transaction:
the worker's expiry job (retried on its next 30 s cycle, see [TELEMETRY.md](TELEMETRY.md)), and the same user
calling `create_reservation` and `cancel_reservation` at the same moment while their reservation is already overdue.
The wallet is always locked last, so wallet flows cannot deadlock with each other.

Diagram sources: [`docs/diagrams/*.mmd`](diagrams/), rendered PNG/SVG next to them (see [diagrams/README.md](diagrams/README.md)).
