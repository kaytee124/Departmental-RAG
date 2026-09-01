"""Auth provider factory."""

from functools import lru_cache

from app.auth.base import IdentityProvider
from app.auth.entra_provider import EntraIdentityProvider
from app.auth.local_provider import LocalIdentityProvider
from app.core.config import get_settings


@lru_cache
def get_identity_provider() -> IdentityProvider:
    mode = get_settings().auth_provider_mode
    if mode == "local":
        return LocalIdentityProvider()
    if mode == "entra":
        return EntraIdentityProvider()
    raise ValueError(f"Unknown AUTH_PROVIDER_MODE: {mode}")
