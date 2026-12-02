"""Whole-document text for supported Knowledge-folder files.

The indexer reads documents page by page through ``page_source``; this module
keeps the simple "give me the text" entry point for callers that want one string.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings, get_settings
from app.rag.ingestion.page_source import SUPPORTED_SUFFIXES, open_page_source

__all__ = ["SUPPORTED_SUFFIXES", "parse_file"]


def parse_file(path: Path, *, settings: Settings | None = None) -> str:
    """Return the document as one string. Avoid for very large PDFs."""
    cfg = settings or get_settings()
    source = open_page_source(
        path,
        pdf_backend=cfg.rag_pdf_backend,
        cache_dir=cfg.rag_page_cache_dir,
        engine=cfg.rag_pdf_engine,
    )
    return "\n\n".join(page.text.strip() for page in source.pages())
