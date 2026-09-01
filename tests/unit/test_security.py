"""Unit tests for password hashing and thin JWT encode/decode."""

import jwt
import pytest
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)


def test_password_hash_round_trip() -> None:
    hashed = hash_password("Secret123!")
    assert hashed != "Secret123!"
    assert verify_password("Secret123!", hashed) is True
    assert verify_password("wrong", hashed) is False


def test_access_token_thin_claims() -> None:
    token = create_access_token(42)
    payload = decode_token(token, expected_type="access")
    assert payload["sub"] == "42"
    assert payload["token_type"] == "access"
    assert "exp" in payload
    assert "iat" in payload
    assert "permissions" not in payload
    assert "department" not in payload
    assert "role" not in payload


def test_refresh_token_type_enforced() -> None:
    access = create_access_token(1)
    refresh = create_refresh_token(1)
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(access, expected_type="refresh")
    payload = decode_token(refresh, expected_type="refresh")
    assert payload["token_type"] == "refresh"
