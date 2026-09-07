"""Environment-driven application settings."""

import json
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Pydantic Settings — env-driven config for Phase 2."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Enterprise AI Platform Backend"
    environment: str = "local"
    log_level: str = "INFO"

    # Claude client selection — live impl deferred to Phase 3
    claude_client_mode: Literal["mock", "live"] = "mock"

    # Placeholder only in Phase 1 — never required to run
    anthropic_api_key: str | None = None

    # Comma-separated CORS origins (frontend hosted separately)
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
    )

    # Auth / JWT
    auth_provider_mode: Literal["local", "entra"] = "local"
    database_url: str = Field(
        default="postgresql+psycopg://eap:eap@localhost:5432/eap",
    )
    jwt_secret: str = Field(default="dev-only-change-me-phase2-secret-key!!")
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_minutes: int = 60
    jwt_refresh_ttl_days: int = 7

    # Bootstrap admin (scripts/bootstrap_admin.py)
    bootstrap_admin_email: str = "admin@example.com"
    bootstrap_admin_password: str = "ChangeMeAdmin123!"
    bootstrap_admin_full_name: str = "Platform Admin"
    bootstrap_admin_department: str = "finance"

    # RA cashout reconciliation (Phase 3)
    recon_incoming_dir: str = "data/reconciliation/incoming"
    recon_output_dir: str = "data/reconciliation/output"
    recon_watch_enabled: bool = False
    # Filename substring patterns -> source key (admin-editable; longest pattern wins).
    recon_filename_patterns: str = Field(
        default=(
            '{"interpay": ["interpay"], "interpush": ["interpush"], '
            '"ep_remit": ["ep_remit", "ep remit", "epremit"], '
            '"ghipss": ["ghipss", "ghipps"], '
            '"tcs": ["tcs"], "ar_airteltigo": ["airteltigo", "ar_export", "_ar_"], '
            '"ep_voda": ["voda"]}'
        ),
    )
    # Interpay "OVA Name" substrings -> counterparty source key, for the
    # MISSING_IN_COUNTERPARTY reverse check (longest pattern wins).
    recon_ova_name_map: str = Field(
        default=(
            '{"interpush": ["interpush"], '
            '"ep_remit": ["epremit", "ep remit", "emergent remittance"], '
            '"ep_voda": ["voda"], "ghipss": ["ghipss", "mtn", "airtel", "telecel"], '
            '"tcs": ["tcs"], "ar_airteltigo": ["airteltigo"]}'
        ),
    )
    # Interpush internal/float-account names (brief §2.3) — comma list, case-insensitive.
    recon_interpush_internal_names: str = "Interpush OVA,Blupay,Emergent Remittance"
    # EP Voda internal transfers: Reason Type containing this substring (brief §2.4).
    recon_ep_voda_internal_reason_substring: str = "funds transfer"
    # Auto-run fires once Interpay is staged for a date and no file for that
    # date has changed within the settle window — so a partial folder dump
    # (e.g. missing GHIPSS/Voda) still auto-generates the report.
    recon_autorun_settle_seconds: int = 60
    # Poll interval backing the settle check (events stop once copying stops).
    recon_watch_poll_seconds: int = 20
    # Local mock S3 root for platform chat stubs (no real AWS).
    mock_s3_root: str = "data/mock_s3"
    mock_s3_bucket: str = "ep-ai-recon"

    # Phase 4 RAG
    rag_documents_root: str = "data/company_documents"
    rag_qdrant_url: str = ":memory:"
    rag_collection_name: str = "org_knowledge"
    # Used when RAG_EMBEDDER_MODE=hash; ST provider sets dims from the model.
    rag_embedding_dims: int = 64
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 50
    rag_dense_top_k: int = 8
    rag_sparse_top_k: int = 8
    rag_rerank_top_k: int = 5
    rag_scan_enabled: bool = False
    # sentence_transformers = local neural (default); hash = CI/offline fallback only
    rag_embedder_mode: Literal["sentence_transformers", "hash"] = "sentence_transformers"
    rag_st_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    # Minimum dense cosine similarity for a hit to count as on-topic company context.
    rag_min_relevance_score: float = 0.25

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
