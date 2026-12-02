"""Shared FastAPI dependencies — live user lookup and RBAC checks."""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.agents.router import DepartmentRouter
from app.auth import get_identity_provider, rbac_service
from app.auth.base import IdentityProvider
from app.core.config import Settings, get_settings
from app.core.security import decode_token
from app.db.session import SessionLocal, get_db
from app.integrations.claude.client import ClaudeClient, get_claude_client
from app.models.user import User

logger = logging.getLogger("app.auth")
bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]


@lru_cache
def get_claude_client_dep() -> ClaudeClient:
    settings = get_settings()
    return get_claude_client(settings.claude_client_mode)


@lru_cache
def get_rag_service_dep():
    from app.rag.service import get_rag_service

    return get_rag_service()


@lru_cache
def get_department_router() -> DepartmentRouter:
    settings = get_settings()
    return DepartmentRouter(
        get_claude_client_dep(),
        claude_mocked=settings.claude_client_mode == "mock",
        rag_service=get_rag_service_dep(),
    )


def get_app_settings() -> Settings:
    return get_settings()


def get_idp() -> IdentityProvider:
    return get_identity_provider()


def get_current_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> User:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        logger.info(
            "auth denied",
            extra={"reason": "invalid_token", "status_code": 401},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Load the user in a session of its own and hand back a detached instance
    # (role + department eagerly loaded). The request's session therefore does
    # not open a transaction here, so no pooled connection sits "idle in
    # transaction" while this request waits for its next request-pool thread —
    # the convoy that exhausted the pool under load.
    with SessionLocal() as auth_db:
        user = auth_db.scalar(
            select(User)
            .options(joinedload(User.role), joinedload(User.department_rel))
            .where(User.id == user_id)
        )
    if user is None or not user.is_active:
        logger.info(
            "auth denied",
            extra={
                "reason": "inactive_or_missing_user",
                "user_id": user_id,
                "status_code": 401,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive user",
            headers={"WWW-Authenticate": "Bearer"},
        )

    request.state.user_id = user.id
    request.state.user_department = user.department_key
    request.state.user_role = user.role.name if user.role else None
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_department(expected: str, user: User) -> None:
    """Department-scoped routes require an exact match. Superadmin (no dept) is denied."""
    if user.department_key != expected:
        logger.info(
            "auth denied",
            extra={
                "reason": "department_mismatch",
                "user_id": user.id,
                "user_department": user.department_key,
                "expected_department": expected,
                "status_code": 403,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Department mismatch: token user is '{user.department_key}', "
            f"path requires '{expected}'",
        )


def _release_connection(db: Session) -> None:
    """End the implicit read transaction so the connection returns to the pool.

    Dependency hops and the endpoint body run on separate request-pool threads;
    a connection held across the gap is idle in transaction and unavailable to
    everyone else. Nothing is loaded into the session at this point, so there is
    no instance state to expire.
    """
    db.rollback()


def require_permission(permission_key: str) -> Callable[..., User]:
    def _dependency(request: Request, db: DbSession, user: CurrentUser) -> User:
        granted = rbac_service.role_has_permission(db, user.role_id, permission_key)
        _release_connection(db)
        if not granted:
            logger.info(
                "auth denied",
                extra={
                    "reason": "permission_denied",
                    "user_id": user.id,
                    "permission_key": permission_key,
                    "role_id": user.role_id,
                    "status_code": 403,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission_key}",
            )
        request.state.permission_checked = permission_key
        return user

    return _dependency


def require_any_permission(*permission_keys: str) -> Callable[..., User]:
    """Live RBAC check that passes when the user's role holds ANY of the keys."""

    def _dependency(request: Request, db: DbSession, user: CurrentUser) -> User:
        for permission_key in permission_keys:
            if rbac_service.role_has_permission(db, user.role_id, permission_key):
                _release_connection(db)
                request.state.permission_checked = permission_key
                return user
        _release_connection(db)
        logger.info(
            "auth denied",
            extra={
                "reason": "permission_denied",
                "user_id": user.id,
                "permission_key": ",".join(permission_keys),
                "role_id": user.role_id,
                "status_code": 403,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing any of permissions: {', '.join(permission_keys)}",
        )

    return _dependency
