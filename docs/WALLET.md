# Wallet & fines (module 5)

## Idea

Every user has a wallet in KZT. Money moves only through an **append-only ledger** (`wallet_transactions`); the
balance on the wallet row is a cached sum of that ledger, changed in the same transaction as the ledger row and only
while the wallet row is locked (`SELECT ... FOR UPDATE`). Ride payments and parking fines are debited from the
wallet; a mistaken fine is cancelled by a new refund row, never by editing or deleting the old one.

## Tables (migration 0005)

- `wallets`: id, user_id (**UNIQUE**, one wallet per user), balance `NUMERIC(12,2)`, currency, created_at, updated_at.
  Created lazily on first use with `INSERT ... ON CONFLICT DO NOTHING` (two parallel first requests cannot create two
  wallets).
- `wallet_transactions`: id, wallet_id, type `TOPUP | RIDE_PAYMENT | FINE | FINE_REFUND`, amount (signed),
  balance_after, ride_id NULL, fine_id NULL, created_at.
  - `CHECK`: `TOPUP` / `FINE_REFUND` are positive, `RIDE_PAYMENT` / `FINE` are negative, zero is impossible.
  - Partial unique index `uq_wallet_tx_ride_payment (ride_id) WHERE type='RIDE_PAYMENT'`: a ride is charged once.
  - Partial unique index `uq_wallet_tx_fine_type (fine_id, type)`: a fine is charged once and refunded once.
  - Trigger `trg_wallet_transactions_append_only` raises on any `UPDATE` or `DELETE`.
  - Index `(wallet_id, created_at)` for the history page.
- `fines`: id, user_id, ride_id, zone_id (the NO_PARKING / FORBIDDEN zone, `SET NULL` if the zone is deleted),
  lat, lng, amount, currency, reason, status `CHARGED | CANCELLED`, issued_by (admin), created_at, cancelled_at.
  Partial unique index `uq_fines_ride_charged (ride_id) WHERE status='CHARGED'`: at most one active fine per ride.

Money is `NUMERIC`, never float (same rule as module 2).

## Endpoints

| Method | Path                           | Who         | Notes                                                                         |
| ------ | ------------------------------ | ----------- | ----------------------------------------------------------------------------- |
| GET    | `/api/v1/wallet`               | user        | own wallet; created with balance 0 on first access                            |
| POST   | `/api/v1/wallet/topup`         | user        | `{amount}` > 0, 2 decimals; **Idempotency-Key**; balance capped at 500 000    |
| GET    | `/api/v1/wallet/transactions`  | user        | own ledger, newest first; filter `type`, `limit`, `offset`                    |
| POST   | `/api/v1/fines`                | admin       | `{ride_id, lat?, lng?, amount?, reason?}`; **Idempotency-Key**                |
| POST   | `/api/v1/fines/{id}/cancel`    | admin       | refund as a new `FINE_REFUND` row; **Idempotency-Key**                        |
| GET    | `/api/v1/fines`                | user/admin  | user: own fines; admin: all, optional `user_id`; filter `status`              |
| GET    | `/api/v1/fines/{id}`           | owner/admin |                                                                               |

## Business rules

- **Ride payment.** `POST /rides/{id}/end` creates the payment (module 2) and, in the same transaction, debits the
  ride owner's wallet (also when an admin ends the ride). The debit always succeeds, so a rider is never stuck in a
  ride because of money: the balance may become **negative** (debt).
- **Debt blocks the next ride.** `POST /rides/start` returns `402 wallet_negative_balance` while the balance is below
  zero. A user who never topped up has balance 0 and may ride (pay-after model); the first ride creates the debt.
- **Parking fine.** Module 3 does not let a ride *end* in a NO_PARKING / FORBIDDEN zone, so a fine is for a scooter
  that is *found* there after the ride (rolled from the parking spot, or its real position arrives by telemetry).
  An admin issues it for a ride; the server checks it:
  1. the ride exists and is `FINISHED` (`409 ride_not_finished`);
  2. nobody started a ride on this scooter after it (`409 scooter_ridden_since`) — otherwise the next rider moved it;
  3. the point (`lat`/`lng` from the request, or the scooter's current position if omitted) is inside an active
     NO_PARKING or FORBIDDEN zone (`409 not_in_no_parking_zone`);
  4. the ride has no charged fine yet (`409 fine_already_issued`).
  The amount defaults to `FINE_NO_PARKING_AMOUNT` (2000.00 KZT) and is debited from the rider's wallet.
- **Cancel.** A charged fine becomes `CANCELLED`; the same amount is credited back as `FINE_REFUND`
  (`409 fine_not_charged` if it is already cancelled). After a cancellation the ride may be fined again.

## Concurrency

| Race                                         | Protection                                                                       |
| -------------------------------------------- | -------------------------------------------------------------------------------- |
| two top-ups / a top-up and a ride payment    | wallet row `FOR UPDATE`: changes are serialized, no lost update                  |
| retried top-up / fine / ride end (same key)  | `run_idempotent()`: one ledger row, the retry gets the stored response           |
| two admins fine the same ride                | ride row `FOR UPDATE` + partial unique index on `fines` → one `201`, others `409` |
| first access from two requests               | `INSERT ... ON CONFLICT DO NOTHING` on `wallets.user_id`                          |
| someone "fixes" money with SQL               | append-only trigger on `wallet_transactions`                                     |

Lock order: ride → scooter → wallet (ride end), ride → wallet (fine), fine → wallet (cancel), wallet only (top-up).
No flow locks the wallet first and then something else, so these flows cannot deadlock with each other.

Invariant checked in the tests: for every wallet, `balance = SUM(wallet_transactions.amount)`.

## Configuration

`FINE_NO_PARKING_AMOUNT` (default `2000.00`), `WALLET_MAX_TOPUP` (maximum balance after a top-up, default
`500000.00`).

## Tests

`tests/integration/test_wallet.py`: lazy wallet, top-up validation and idempotency, ride debit, debt blocks the next
ride, admin-ended ride charges the rider, 10 parallel top-ups (no lost update, `balance_after` strictly increasing),
parallel top-ups with one key, parallel ride end with one key, append-only trigger, fine lifecycle (charge, replay,
duplicate, RBAC, visibility, cancel + refund, re-fine), default position from the scooter, fine rules, parallel fines
for one ride.

## Known limitations

- There is no real payment provider: a top-up is trusted as is (in production it would be confirmed by the
  provider's webhook).
- One currency (KZT). Wallets, tariffs and fines are not converted between currencies.
- `POST /rides/start` reads the balance without a lock, so a fine issued at the same moment can let one ride start
  with a fresh debt; the next start is blocked.
- No automatic fines: the worker does not yet compare telemetry with zones after a ride.
- No withdrawal / refund to a card; no debt collection beyond blocking new rides.
