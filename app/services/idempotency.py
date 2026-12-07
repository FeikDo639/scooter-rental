"""Idempotency keys for mutating requests.

Protocol (see docs/ARCHITECTURE.md):
  * Client sends `Idempotency-Key: <uuid>` on POST requests.
  * The key row is INSERTed in the SAME transaction as the business change.
    If two requests with the same key race, the second one blocks on the
    unique index until the first commits, then sees the stored response.
  * A replay with the same key but a different body -> 422.
  * Failed requests (exceptions) roll back the key too, so the client may retry.
"""
import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.idempotency import IdempotencyKey


def request_fingerprint(method: str, path: str, payload: Any) -> str:
    body = json.dumps(jsonable_encoder(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{method.upper()} {path}\n{body}".encode()).hexdigest()


def _replay(row: IdempotencyKey, fingerprint: str) -> tuple[int, dict]:
    if row.request_hash != fingerprint:
        raise AppError(422, "idempotency_key_reused", "Idempotency-Key was already used with a different request")
    if row.status_code is None:  # cannot normally happen: row is committed together with the response
        raise AppError(409, "idempotency_in_progress", "Request with this key is still being processed")
    return row.status_code, row.response_body


def run_idempotent(
    db: Session,
    *,
    user_id: uuid.UUID,
    key: str | None,
    method: str,
    path: str,
    payload: Any,
    handler: Callable[[], tuple[int, Any]],
) -> tuple[int, Any, bool]:
    """Execute `handler` at most once per (user, key). Returns (status, body, replayed).

    `handler` must do its DB work on `db` WITHOUT committing; this function commits.
    """
    if not key:
        status, body = handler()
        db.commit()
        return status, jsonable_encoder(body), False

    if len(key) > 128:
        raise AppError(400, "invalid_idempotency_key", "Idempotency-Key must be at most 128 characters")

    fingerprint = request_fingerprint(method, path, payload)
    existing = db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key))
    if existing:
        return (*_replay(existing, fingerprint), True)

    inserted_id = db.execute(
        insert(IdempotencyKey)
        .values(id=uuid.uuid4(), user_id=user_id, key=key, method=method, path=path, request_hash=fingerprint)
        .on_conflict_do_nothing(constraint="uq_idempotency_user_key")
        .returning(IdempotencyKey.id)
    ).scalar()

    if inserted_id is None:
        # A concurrent request with the same key committed first -> replay its result.
        db.rollback()
        existing = db.scalar(
            select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
        )
        return (*_replay(existing, fingerprint), True)

    try:
        status, body = handler()
        body = jsonable_encoder(body)
        row = db.get(IdempotencyKey, inserted_id)
        row.status_code = status
        row.response_body = body
        db.commit()
    except Exception:
        db.rollback()
        raise
    return status, body, False
