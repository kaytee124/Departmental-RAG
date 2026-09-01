"""Unit tests for LocalIdentityProvider."""

import pytest
from app.auth.local_provider import LocalIdentityProvider
from app.core.security import hash_password
from app.models.role import Role
from app.models.user import User
from app.schemas.auth import LoginRequest
from app.shared.exceptions import InvalidCredentialsError
from sqlalchemy import select


@pytest.fixture
def local_user(db, clean_users) -> User:
    role = db.scalar(select(Role).where(Role.name == "User", Role.department == "finance"))
    assert role is not None
    user = User(
        email="local@example.com",
        full_name="Local User",
        hashed_password=hash_password("Password123!"),
        department="finance",
        role_id=role.id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_local_provider_success(db, local_user: User) -> None:
    idp = LocalIdentityProvider()
    result = idp.authenticate(
        db,
        LoginRequest(email="local@example.com", password="Password123!"),
    )
    assert result.user_id == local_user.id
    assert result.identity.user == "Local User"
    assert result.identity.department == "finance"
    assert result.identity.role == "User"
    assert result.identity.permissions == ["finance.read"]


def test_local_provider_bad_password(db, local_user: User) -> None:
    idp = LocalIdentityProvider()
    with pytest.raises(InvalidCredentialsError):
        idp.authenticate(
            db,
            LoginRequest(email="local@example.com", password="wrong"),
        )


def test_local_provider_unknown_email(db, clean_users) -> None:
    idp = LocalIdentityProvider()
    with pytest.raises(InvalidCredentialsError):
        idp.authenticate(
            db,
            LoginRequest(email="missing@example.com", password="Password123!"),
        )
