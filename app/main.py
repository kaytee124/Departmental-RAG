"""FastAPI app factory — startup, CORS, logging, router mounting."""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import RequestIdLoggingMiddleware, setup_logging
from app.openapi_meta import OPENAPI_DESCRIPTION, OPENAPI_TAGS

logger = logging.getLogger("app.main")


def _reap_orphaned_runs(settings: Settings) -> None:
    """Fail reconciliation runs a previous process left `running`/`queued`."""
    from app.db.session import SessionLocal
    from app.revenue_assurance.runner import reap_stale_runs

    try:
        db = SessionLocal()
        try:
            reap_stale_runs(db, settings)
        finally:
            db.close()
    except Exception:  # noqa: BLE001 — the DB may still be starting; routes reap later
        logger.warning("startup reap of stale reconciliation runs skipped", exc_info=True)


def _warmup_rag_models() -> None:
    """Load MiniLM (+ CrossEncoder when configured) so first Ask is not cold."""
    try:
        from app.rag.retrieval.reranker import CrossEncoderReranker
        from app.rag.schemas import RetrievedChunk
        from app.rag.service import get_rag_service

        svc = get_rag_service()
        svc.embedder.embed("warmup")
        reranker = getattr(svc.retriever, "_reranker", None)
        if isinstance(reranker, CrossEncoderReranker):
            dummy = RetrievedChunk(
                chunk_id="warmup",
                document_id="warmup",
                department_id="warmup",
                filename="warmup.txt",
                text="warmup passage",
                score=0.0,
            )
            reranker.rerank("warmup", [dummy], top_k=1)
        logger.info("RAG model warmup complete")
    except Exception:  # noqa: BLE001 — boot must succeed even if HF/cache is slow
        logger.warning("RAG model warmup failed", exc_info=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    threading.Thread(target=_warmup_rag_models, name="rag-warmup", daemon=True).start()
    _reap_orphaned_runs(settings)
    watcher = None
    knowledge_watcher = None
    if settings.recon_watch_enabled:
        from app.revenue_assurance.ingestion.watcher import start_watcher

        watcher = start_watcher(settings)
    if settings.rag_scan_enabled and settings.rag_vector_backend == "postgres":
        from app.rag.ingestion.watcher import start_knowledge_watcher

        try:
            knowledge_watcher = start_knowledge_watcher(settings)
        except Exception:  # noqa: BLE001 — boot must succeed even if scan fails
            logger.warning("knowledge watcher failed to start", exc_info=True)
    yield
    if knowledge_watcher is not None:
        knowledge_watcher.stop()
        knowledge_watcher.join(timeout=5)
    if watcher is not None:
        watcher.stop()
        watcher.join(timeout=5)
    from app.revenue_assurance.executor import shutdown_run_executor

    shutdown_run_executor()


POOL_BUSY_RETRY_AFTER = 5


async def _pool_timeout_handler(request: Request, exc: PoolTimeoutError) -> JSONResponse:
    """A DB pool checkout timed out: the API is saturated, not broken.

    Answer 503 + Retry-After (one warning line, no traceback) so clients and the
    portal can back off instead of surfacing an opaque 500.
    """
    logger.warning(
        "database pool exhausted; %s %s answered 503 (%s)",
        request.method,
        request.url.path,
        str(exc).split("\n", 1)[0],
    )
    return JSONResponse(
        status_code=503,
        content={
            "detail": "The service is busy right now; try again in a few seconds",
        },
        headers={"Retry-After": str(POOL_BUSY_RETRY_AFTER)},
    )


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version="0.5.0",
        description=OPENAPI_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Let browsers read the server-chosen filename on workbook/artifact downloads.
        expose_headers=["Content-Disposition"],
    )
    application.add_middleware(RequestIdLoggingMiddleware)
    application.add_exception_handler(PoolTimeoutError, _pool_timeout_handler)
    application.include_router(api_router)
    return application


app = create_app()
