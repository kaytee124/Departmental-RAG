"""Entra ID identity provider — stub until a later phase."""

from sqlalchemy.orm import Session

from app.auth.base import AuthResult, IdentityProvider
from app.schemas.auth import LoginRequest


class EntraIdentityProvider(IdentityProvider):
    def authenticate(self, db: Session, credentials: LoginRequest) -> AuthResult:
        # TODO(Phase X): implement Microsoft Entra ID / OIDC authentication
        raise NotImplementedError(
            "EntraIdentityProvider is not implemented yet. "
            "Set AUTH_PROVIDER_MODE=local or wait for Entra ID integration."
        )
