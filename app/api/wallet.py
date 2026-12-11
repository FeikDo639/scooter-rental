from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, IdempotencyKeyHeader
from app.core.config import get_settings
from app.models.wallet import Wallet, WalletTransaction, WalletTxType
from app.schemas.wallet import TopUpOut, TopUpRequest, WalletOut, WalletTransactionOut
from app.services import wallet_service
from app.services.idempotency import run_idempotent

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet"])


@router.get("", response_model=WalletOut)
def get_wallet(db: DbSession, user: CurrentUser) -> Wallet:
    """Current user's wallet (created with balance 0 on first access)."""
    wallet = db.scalar(select(Wallet).where(Wallet.user_id == user.id))
    if wallet is None:
        wallet = wallet_service.lock_wallet(db, user.id)
        db.commit()
    return wallet


@router.post("/topup", response_model=TopUpOut, status_code=201)
def top_up(
    body: TopUpRequest,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    idem_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """Add money to the wallet. Send an Idempotency-Key: a retried top-up must not credit twice."""

    def handler():
        wallet, tx = wallet_service.top_up(db, user.id, body.amount, get_settings().wallet_max_topup)
        out = TopUpOut(wallet=WalletOut.model_validate(wallet), transaction=WalletTransactionOut.model_validate(tx))
        return 201, out.model_dump(mode="json")

    status_code, payload, replayed = run_idempotent(
        db,
        user_id=user.id,
        key=idem_key,
        method="POST",
        path=request.url.path,
        payload=body.model_dump(),
        handler=handler,
    )
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


@router.get("/transactions", response_model=list[WalletTransactionOut])
def list_transactions(
    db: DbSession,
    user: CurrentUser,
    type: Annotated[WalletTxType | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WalletTransaction]:
    """Ledger of the current user's wallet, newest first."""
    q = select(WalletTransaction).join(Wallet, Wallet.id == WalletTransaction.wallet_id).where(Wallet.user_id == user.id)
    if type is not None:
        q = q.where(WalletTransaction.type == type.value)
    q = q.order_by(WalletTransaction.created_at.desc(), WalletTransaction.id).limit(limit).offset(offset)
    return list(db.scalars(q).all())
