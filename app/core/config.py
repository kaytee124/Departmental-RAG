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
    claude_model: str = "claude-opus-4-8"
    claude_max_tokens: int = 4096
    # Ask Mode writer: local Ollama by default; the client may send llm=claude per request.
    ask_llm_default: Literal["ollama", "claude"] = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_ask_model: str = "qwen2.5:7b"
    ollama_ask_timeout_seconds: float = Field(default=180.0, gt=0)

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
    # SQLAlchemy pool per worker process. Size it so workers x (pool_size +
    # max_overflow) + reconciliation workers stays under Postgres max_connections
    # (100 by default). A short timeout fails a saturated request fast instead
    # of parking its thread for 30 s while it holds other requests' connections.
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_pool_timeout: float = Field(default=10.0, gt=0)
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
            '"ep_voda": ["voda"], "ghipss": ["ghipss", "mtn", "telecel"], '
            '"tcs": ["tcs"], "ar_airteltigo": ["airteltigo", "airtel"]}'
        ),
    )
    recon_interpush_internal_names: str = "Interpush OVA,Blupay,Emergent Remittance"
    recon_ep_voda_internal_reason_substring: str = "funds transfer"
    recon_autorun_settle_seconds: int = 60
    recon_watch_poll_seconds: int = 20
    # Reconciliation runs execute on a dedicated per-worker thread pool (not the
    # request pool); extra runs wait in status "queued".
    recon_max_concurrent_runs: int = Field(default=2, ge=1)
    # POST /run answers 429 while this many runs are queued or running (all workers).
    recon_max_queued_runs: int = Field(default=20, ge=1)
    # A "running" run whose heartbeat is older than this lost its worker -> failed.
    recon_run_stale_seconds: int = Field(default=300, ge=10)
    # A "queued" run older than this was never picked up by any worker -> failed.
    recon_queued_stale_seconds: int = Field(default=3600, ge=60)
    # How often an idle run slot looks for queued runs other workers accepted
    # (0 = only when one of this worker's own runs finishes).
    recon_queue_poll_seconds: float = Field(default=5.0, ge=0)
    mock_s3_root: str = "data/mock_s3"
    mock_s3_bucket: str = "ep-ai-recon"

    rag_documents_root: str = "data/company_documents"
    rag_vector_backend: Literal["postgres", "memory"] = "postgres"
    rag_embedding_dims: int = 384
    # Characters per chunk. all-MiniLM-L6-v2 reads about 256 tokens, roughly 1,000 characters.
    rag_chunk_size: int = 1000
    rag_chunk_overlap: int = 100
    # Candidates each search contributes before they are merged and reranked, and
    # how many passages a search returns.
    rag_dense_top_k: int = 8
    rag_sparse_top_k: int = 8
    rag_rerank_top_k: int = 5
    # Keyword search needs every word of the question in one chunk. With the
    # fallback, chunks that hold only some of the words fill the rest of its list.
    rag_sparse_fallback: bool = False
    # What orders the merged candidates: "lexical" counts shared words (no model),
    # "cross_encoder" has a local model read the question with each passage. The
    # defaults here need no model, which is what CI and offline runs use; the
    # values that did best on the policy test set are in .env.example.
    rag_reranker_mode: Literal["lexical", "cross_encoder"] = "lexical"
    rag_reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    # The cross-encoder reads at most this many of the merged candidates. Its time
    # grows with them: about 0.4 s for 20 and 1.9 s for 50 on a laptop CPU.
    rag_rerank_candidates: int = Field(default=20, ge=1)
    # Startup + live Knowledge folder sync (index new/changed, purge deleted).
    # Default false keeps CI/unit quiet; enable via .env / Compose for deploy.
    rag_scan_enabled: bool = False
    rag_scan_settle_seconds: float = Field(default=5.0, ge=0)
    rag_scan_poll_seconds: int = Field(default=60, ge=1)
    rag_embedder_mode: Literal["sentence_transformers", "hash"] = "sentence_transformers"
    rag_st_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    # Text put in front of a question or a passage before it is embedded, for
    # models trained with one (see LocalSentenceTransformerProvider).
    rag_st_query_prefix: str = ""
    rag_st_passage_prefix: str = ""
    # Embed each chunk together with its document title and heading path. The
    # stored text of the chunk stays as it is.
    rag_embed_context: bool = False
    # Take the spaces and dashes that only line a Markdown table's columns up out
    # of the table before it is chunked, so that more of its rows fit in a chunk.
    rag_compact_tables: bool = False
    rag_min_relevance_score: float = 0.25
    # Where PDF text comes from when indexing:
    #   pypdf  read the text layer in-process (no OCR, no layout); works everywhere.
    #   cache  read per-page Markdown written by tools/pdf_convert (Marker, optional
    #          VLM). A PDF that has not been converted is reported as
    #          needs_conversion and left unindexed, never parsed with pypdf instead.
    rag_pdf_backend: Literal["cache", "pypdf"] = "pypdf"
    rag_page_cache_dir: str = "data/rag_cache"
    # Cache entry to read: the engine id pdf-convert printed, e.g. "marker-fast" or
    # "marker-fast+fig-qwen2.5vl-7b+tab-qwen2.5vl-7b". Converter options live on its
    # command line.
    rag_pdf_engine: str = "marker-fast"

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
