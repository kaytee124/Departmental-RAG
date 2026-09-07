"""FastAPI app factory — startup, CORS, logging, router mounting."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import RequestIdLoggingMiddleware, setup_logging
from app.openapi_meta import OPENAPI_DESCRIPTION, OPENAPI_TAGS


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    watcher = None
    if settings.recon_watch_enabled:
        from app.revenue_assurance.ingestion.watcher import start_watcher

        watcher = start_watcher(settings)
    yield
    if watcher is not None:
        watcher.stop()
        watcher.join(timeout=5)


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
    )
    application.add_middleware(RequestIdLoggingMiddleware)
    application.include_router(api_router)
    return application


app = create_app()
