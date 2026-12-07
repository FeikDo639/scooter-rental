import jwt
import pytest

from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.services.idempotency import request_fingerprint


def test_password_hash_roundtrip():
    h = hash_password("s3cret-pass", iterations=1000)
    assert h.startswith("pbkdf2_sha256$1000$")
    assert verify_password("s3cret-pass", h)
    assert not verify_password("wrong", h)


def test_password_hash_is_salted():
    assert hash_password("same", iterations=1000) != hash_password("same", iterations=1000)


@pytest.mark.parametrize("bad", ["", "garbage", "md5$1$a$b"])
def test_verify_rejects_malformed_hash(bad):
    assert verify_password("x", bad) is False


def test_jwt_roundtrip_and_tamper_detection():
    token = create_access_token("user-1", "admin")
    payload = decode_access_token(token)
    assert payload["sub"] == "user-1" and payload["role"] == "admin"
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(token[:-2] + ("AA" if not token.endswith("AA") else "BB"))


def test_fingerprint_is_stable_and_order_independent():
    a = request_fingerprint("post", "/x", {"a": 1, "b": 2})
    b = request_fingerprint("POST", "/x", {"b": 2, "a": 1})
    assert a == b
    assert a != request_fingerprint("POST", "/x", {"a": 2, "b": 2})
    assert a != request_fingerprint("POST", "/y", {"a": 1, "b": 2})
