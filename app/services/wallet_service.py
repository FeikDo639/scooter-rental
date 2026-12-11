"""Wallet balance and its append-only ledger.

Every balance change goes through `_post()`, which runs on a wallet row that the caller locked with
`SELECT ... FOR UPDATE` (see `lock_wallet()`). Concurrent top-ups, ride payments and fines on one wallet are
therefore serialized, and `wallet.balance` always equals the sum of its `wallet_transactions.amount`.

Lock order across the app: ride -> scooter -> wallet (ride end), ride -> wallet (fine), fine -> wallet (cancel).
No path locks a wallet first and then a ride / scooter / fine, so these flows cannot deadlock with each other.
"""

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.wallet import Wallet, WalletTransaction, WalletTxType

_CENT = Decimal("0.01")


def lock_wallet(db: Session, user_id: uuid.UUID) -> Wallet:
    """Return the user's wallet locked FOR UPDATE, creating it on first use.

    `INSERT ... ON CONFLICT DO NOTHING` makes the creation race-free: two first-time requests both try to insert,
    one wins, and both then lock the same row.
    """
    db.execute(
        insert(Wallet)
        .values(id=uuid.uuid4(), user_id=user_id, balance=Decimal("0.00"), currency="KZT")
        .on_conflict_do_nothing(index_elements=[Wallet.user_id])
    )
    return db.scalar(select(Wallet).where(Wallet.user_id == user_id).with_for_update().execution_options(populate_existing=True))


def get_balance(db: Session, user_id: uuid.UUID) -> Decimal:
    """Unlocked read; a user without a wallet has balance 0."""
    balance = db.scalar(select(Wallet.balance).where(Wallet.user_id == user_id))
    return balance if balance is not None else Decimal("0.00")


def _post(
    db: Session,
    wallet: Wallet,
    tx_type: WalletTxType,
    amount: Decimal,
    *,
    ride_id: uuid.UUID | None = None,
    fine_id: uuid.UUID | None = None,
) -> WalletTransaction:
    amount = amount.quantize(_CENT)
    wallet.balance = (wallet.balance + amount).quantize(_CENT)
    tx = WalletTransaction(
        wallet_id=wallet.id,
        type=tx_type.value,
        amount=amount,
        balance_after=wallet.balance,
        ride_id=ride_id,
        fine_id=fine_id,
    )
    db.add(tx)
    db.flush()
    return tx


def top_up(db: Session, user_id: uuid.UUID, amount: Decimal, max_balance: Decimal) -> tuple[Wallet, WalletTransaction]:
    if amount <= 0:
        raise AppError(422, "invalid_amount", "Top-up amount must be positive")
    wallet = lock_wallet(db, user_id)
    if wallet.balance + amount > max_balance:
        raise AppError(409, "wallet_limit_exceeded", f"Wallet balance cannot exceed {max_balance}")
    tx = _post(db, wallet, WalletTxType.TOPUP, amount)
    return wallet, tx


def charge_ride(db: Session, user_id: uuid.UUID, ride_id: uuid.UUID, amount: Decimal) -> WalletTransaction | None:
    """Debit the ride price. Always succeeds: the balance may become negative (debt). Free rides write nothing."""
    if amount <= 0:
        return None
    wallet = lock_wallet(db, user_id)
    return _post(db, wallet, WalletTxType.RIDE_PAYMENT, -amount, ride_id=ride_id)


def charge_fine(db: Session, user_id: uuid.UUID, fine_id: uuid.UUID, amount: Decimal) -> WalletTransaction:
    wallet = lock_wallet(db, user_id)
    return _post(db, wallet, WalletTxType.FINE, -amount, fine_id=fine_id)


def refund_fine(db: Session, user_id: uuid.UUID, fine_id: uuid.UUID, amount: Decimal) -> WalletTransaction:
    wallet = lock_wallet(db, user_id)
    return _post(db, wallet, WalletTxType.FINE_REFUND, amount, fine_id=fine_id)


def ensure_can_start_ride(db: Session, user_id: uuid.UUID) -> None:
    """A user with a negative balance (unpaid ride or fine) must top up before the next ride."""
    balance = get_balance(db, user_id)
    if balance < 0:
        raise AppError(402, "wallet_negative_balance", f"Wallet balance is {balance}; top up before starting a ride")
