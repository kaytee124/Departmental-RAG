"""POST /auth/login and POST /auth/refresh."""

from __future__ import annotations

import logging
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import DbSession, get_idp
from app.auth.base import IdentityProvider
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.models.user import User
from app.schemas.auth import (
    AccessTokenResponse,
    LoginRequest,
    RefreshRequest,
    TokenResponse,
)
from app.shared.exceptions import InvalidCredentialsError

logger = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Exchange email/password for JWTs",
    description=(
        "Authenticates via the configured identity provider (`AUTH_PROVIDER_MODE=local` "
        "or Entra stub).\n\n"
        '**Sample request:** `{"email":"ra.user@example.com","password":"Password123!"}`\n\n'
        "**Sample response:** access + refresh tokens and an informational identity block.\n\n"
        "**Errors:** `401` invalid credentials; `501` if Entra mode is not implemented."
    ),
    responses={
        401: {"description": "Invalid email or password"},
        501: {"description": "Identity provider not implemented"},
    },
)
def login(
    body: LoginRequest,
    db: DbSession,
    idp: Annotated[IdentityProvider, Depends(get_idp)],
) -> TokenResponse:
    try:
        result = idp.authenticate(db, body)
    except InvalidCredentialsError as exc:
        logger.info(
            "login failed",
            extra={"email": body.email.lower(), "status_code": 401},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        ) from exc
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=str(exc),
        ) from exc

    access = create_access_token(result.user_id)
    refresh = create_refresh_token(result.user_id)
    logger.info(
        "login success",
        extra={
            "user_id": result.user_id,
            "department": result.identity.department,
            "role": result.identity.role,
        },
    )
    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        identity=result.identity,
    )


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    summary="Mint a new access token from a refresh token",
    description=(
        '**Sample request:** `{"refresh_token":"<jwt>"}`\n\n'
        '**Sample response:** `{"access_token":"...","token_type":"bearer"}`\n\n'
        "**Errors:** `401` if the refresh token is invalid/expired or the user is inactive."
    ),
    responses={401: {"description": "Invalid or expired refresh token"}},
)
def refresh(body: RefreshRequest, db: DbSession) -> AccessTokenResponse:
    try:
        payload = decode_token(body.refresh_token, expected_type="refresh")
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        ) from exc

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive user",
        )

    logger.info("token refresh", extra={"user_id": user_id})
    return AccessTokenResponse(access_token=create_access_token(user_id))
