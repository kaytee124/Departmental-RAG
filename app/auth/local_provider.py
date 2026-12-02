"""Local email/password identity provider (temporary until Entra ID)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth import rbac_service
from app.auth.base import AuthResult, IdentityProvider
from app.core.security import verify_password
from app.models.user import User
from app.schemas.auth import IdentityPayload, LoginRequest
from app.shared.exceptions import InvalidCredentialsError


class LocalIdentityProvider(IdentityProvider):
    def authenticate(self, db: Session, credentials: LoginRequest) -> AuthResult:
        user = db.scalar(
            select(User)
            .options(joinedload(User.role), joinedload(User.department_rel))
            .where(User.email == credentials.email.lower())
        )
        if user is not None:
            # Password hashing is hundreds of milliseconds of CPU; do not keep a
            # pooled connection idle in transaction for it (a login burst would
            # otherwise exhaust the pool). The instance keeps its loaded state.
            db.expunge(user)
            if user.role is not None:
                db.expunge(user.role)
            if user.department_rel is not None:
                db.expunge(user.department_rel)
        db.rollback()
        if user is None or not verify_password(credentials.password, user.hashed_password):
            raise InvalidCredentialsError()
        if not user.is_active:
            raise InvalidCredentialsError()

        permissions = rbac_service.list_permission_keys_for_role(db, user.role_id)
        identity = IdentityPayload(
            user=user.full_name,
            department=user.department_key,
            role=user.role.name,
            permissions=permissions,
        )
        return AuthResult(user_id=user.id, identity=identity)
