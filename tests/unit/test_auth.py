import time

import jwt
import pytest

from shared.auth import create_access_token, decode_token, hash_password, verify_password
from shared.config import get_settings
from shared.errors import AppError, Code


def test_password_roundtrip():
    h = hash_password("correct horse battery")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)


def test_token_roundtrip():
    token = create_access_token("u1", "t1", "admin")
    claims = decode_token(token)
    assert claims["sub"] == "u1" and claims["tid"] == "t1" and claims["typ"] == "access"


def test_expired_token_rejected():
    s = get_settings()
    token = jwt.encode(
        {"sub": "u1", "tid": "t1", "role": "admin", "typ": "access",
         "iat": int(time.time()) - 100, "exp": int(time.time()) - 10},
        s.jwt_secret, algorithm="HS256",
    )
    with pytest.raises(AppError) as ei:
        decode_token(token)
    assert ei.value.code == Code.UNAUTHORIZED
