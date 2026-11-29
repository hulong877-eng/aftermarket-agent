import os

import pytest
from pydantic import ValidationError

from shared.config import Settings

os.environ.setdefault("JWT_SECRET", "test-secret-0123456789-abcdefghijklmnop")
os.environ.setdefault("INTERNAL_TOKEN", "test-internal-token-0123456789-abcdef")


def test_placeholder_jwt_rejected():
    with pytest.raises(ValidationError):
        Settings(jwt_secret="CHANGE_ME_32_BYTES_RANDOM",
                 internal_token="test-internal-token-0123456789-abcdef")


def test_short_internal_token_rejected():
    with pytest.raises(ValidationError):
        Settings(jwt_secret="test-secret-0123456789-abcdefghijklmnop",
                 internal_token="short")


def test_valid_secrets_accepted():
    s = Settings(jwt_secret="Ab3dEf6hIj9lMn2pQr5tUv8xYz1C4g7K",
                 internal_token="Zx8Cv5Bn2Mq7Ws4Ed1Rf6Tg9Yh3Uj0Pl")
    assert len(s.internal_token) >= 32
