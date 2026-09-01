"""Abstract IdentityProvider — downstream code must not care which impl produced identity."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.schemas.auth import IdentityPayload, LoginRequest


@dataclass(frozen=True)
class AuthResult:
    user_id: int
    identity: IdentityPayload


class IdentityProvider(ABC):
    @abstractmethod
    def authenticate(self, db: Session, credentials: LoginRequest) -> AuthResult:
        """Verify credentials and return identity for the login response + JWT subject."""
