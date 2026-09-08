"""Environment-driven application settings — secrets come from env only."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import quote_plus

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _assemble_database_url(data: dict[str, Any]) -> str | None:
    raw = data.get("database_url") or data.get("DATABASE_URL")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()

    user = data.get("postgres_user") or data.get("POSTGRES_USER")
    password = data.get("postgres_password")
    if password is None:
        password = data.get("POSTGRES_PASSWORD")
    db_name = data.get("postgres_db") or data.get("POSTGRES_DB")
    host = data.get("postgres_host") or data.get("POSTGRES_HOST") or "localhost"
    port = data.get("postgres_port") or data.get("POSTGRES_PORT") or 5432

    if user and password is not None and db_name:
        return (
            f"postgresql+psycopg://{quote_plus(str(user))}:{quote_plus(str(password))}"
            f"@{host}:{int(port)}/{quote_plus(str(db_name))}"
        )
    return None


class Settings(BaseSettings):
    """Pydantic Settings — env-driven config. No secret defaults in code."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Enterprise AI Platform Backend"
    environment: str = "local"
    log_level: str = "INFO"

    claude_client_mode: Literal["mock", "live"] = "mock"
    anthropic_api_key: str | None = None

    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
    )

    auth_provider_mode: Literal["local", "entra"] = "local"
    # Resolved from DATABASE_URL or POSTGRES_* (see assemble_database_url).
    database_url: str
    postgres_user: str | None = None
    postgres_password: str | None = None
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str | None = None
    jwt_secret: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_minutes: int = 60
    jwt_refresh_ttl_days: int = 7

    bootstrap_admin_email: str = "admin@example.com"
    bootstrap_admin_password: str = Field(min_length=8)
    bootstrap_admin_full_name: str = "Platform Admin"

    recon_incoming_dir: str = "data/reconciliation/incoming"
    recon_output_dir: str = "data/reconciliation/output"
    recon_watch_enabled: bool = False
    recon_filename_patterns: str = Field(
        default=(
            '{"interpay": ["interpay"], "interpush": ["interpush"], '
            '"ep_remit": ["ep_remit", "ep remit", "epremit"], '
            '"ghipss": ["ghipss", "ghipps"], '
            '"tcs": ["tcs"], "ar_airteltigo": ["airteltigo", "ar_export", "_ar_"], '
            '"ep_voda": ["voda"]}'
        ),
    )
    recon_ova_name_map: str = Field(
        default=(
            '{"interpush": ["interpush"], '
            '"ep_remit": ["epremit", "ep remit", "emergent remittance"], '
            '"ep_voda": ["voda"], "ghipss": ["ghipss", "mtn", "airtel", "telecel"], '
            '"tcs": ["tcs"], "ar_airteltigo": ["airteltigo"]}'
        ),
    )
    recon_interpush_internal_names: str = "Interpush OVA,Blupay,Emergent Remittance"
    recon_ep_voda_internal_reason_substring: str = "funds transfer"
    recon_autorun_settle_seconds: int = 60
    recon_watch_poll_seconds: int = 20
    mock_s3_root: str = "data/mock_s3"
    mock_s3_bucket: str = "ep-ai-recon"

    rag_documents_root: str = "data/company_documents"
    rag_vector_backend: Literal["postgres", "memory"] = "postgres"
    rag_embedding_dims: int = 384
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 50
    rag_dense_top_k: int = 8
    rag_sparse_top_k: int = 8
    rag_rerank_top_k: int = 5
    rag_scan_enabled: bool = False
    rag_embedder_mode: Literal["sentence_transformers", "hash"] = "sentence_transformers"
    rag_st_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    rag_min_relevance_score: float = 0.25

    @model_validator(mode="before")
    @classmethod
    def assemble_database_url(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        url = _assemble_database_url(data)
        if url:
            data["database_url"] = url
            return data
        if data.get("database_url") or data.get("DATABASE_URL"):
            return data
        raise ValueError(
            "Database credentials missing: set DATABASE_URL, or set "
            "POSTGRES_USER, POSTGRES_PASSWORD, and POSTGRES_DB "
            "(optional POSTGRES_HOST / POSTGRES_PORT)."
        )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def strip_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def recon_filename_pattern_map(self) -> dict[str, list[str]]:
        return json.loads(self.recon_filename_patterns)

    def recon_ova_source_map(self) -> dict[str, list[str]]:
        return json.loads(self.recon_ova_name_map)

    def recon_interpush_internal_list(self) -> list[str]:
        return [
            n.strip().lower() for n in self.recon_interpush_internal_names.split(",") if n.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
