"""Settings: DATABASE_URL / POSTGRES_* assembly (no secret defaults)."""

from __future__ import annotations

import pytest
from app.core.config import Settings, _assemble_database_url
from pydantic import ValidationError


def test_assemble_prefers_database_url() -> None:
    url = _assemble_database_url(
        {
            "DATABASE_URL": "postgresql+psycopg://a:b@db:5432/app",
            "POSTGRES_USER": "ignored",
            "POSTGRES_PASSWORD": "ignored",
            "POSTGRES_DB": "ignored",
        }
    )
    assert url == "postgresql+psycopg://a:b@db:5432/app"


def test_assemble_from_postgres_parts() -> None:
    url = _assemble_database_url(
        {
            "POSTGRES_USER": "eap",
            "POSTGRES_PASSWORD": "secret",
            "POSTGRES_HOST": "postgres",
            "POSTGRES_PORT": "5432",
            "POSTGRES_DB": "eap",
        }
    )
    assert url == "postgresql+psycopg://eap:secret@postgres:5432/eap"


def test_assemble_missing_pieces_returns_none() -> None:
    assert _assemble_database_url({"POSTGRES_USER": "eap"}) is None


def test_settings_requires_database_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATABASE_URL",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "JWT_SECRET",
        "BOOTSTRAP_ADMIN_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError) as exc:
        Settings(
            jwt_secret="test-secret-phase2-must-be-32bytes!!",
            bootstrap_admin_password="ChangeMeAdmin123!",
            _env_file=None,
        )
    assert "Database credentials missing" in str(exc.value)


def test_settings_assembles_url_from_postgres_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(
        postgres_user="eap",
        postgres_password="eap",
        postgres_host="localhost",
        postgres_port=5432,
        postgres_db="eap",
        jwt_secret="test-secret-phase2-must-be-32bytes!!",
        bootstrap_admin_password="ChangeMeAdmin123!",
        _env_file=None,
    )
    assert settings.database_url == "postgresql+psycopg://eap:eap@localhost:5432/eap"
