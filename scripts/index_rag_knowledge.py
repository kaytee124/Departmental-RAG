#!/usr/bin/env python3
"""Index department Knowledge folders into the RAG vector store.

A file is skipped when neither its content nor the indexing pipeline changed
(PDF engine, chunk settings, embedding model), so changing RAG_EMBEDDER_MODE,
RAG_ST_MODEL, RAG_CHUNK_SIZE or RAG_PDF_ENGINE re-indexes on the next run.
Use --force to re-index everything regardless.

With RAG_PDF_BACKEND=cache, PDFs are read from the page cache written by
tools/pdf_convert. A PDF that has not been converted is listed under
needs_conversion and left unindexed.

Usage:
  uv run python scripts/index_rag_knowledge.py
  uv run python scripts/index_rag_knowledge.py --department hr
  uv run python scripts/index_rag_knowledge.py --force

Exit code: 0 ok (PDFs waiting for conversion are reported, not an error),
1 a document failed to index.
"""

from __future__ import annotations

import argparse
import sys

from app.auth import department_service
from app.core.config import get_settings
from app.core.constants import SEED_RAG_DEPARTMENT_KEYS
from app.db.session import SessionLocal
from app.rag.ingestion.indexer import ensure_knowledge_tree
from app.rag.service import build_rag_service


def main() -> int:
    parser = argparse.ArgumentParser(description="Index RAG Knowledge folders")
    parser.add_argument(
        "--department",
        action="append",
        dest="departments",
        help="Department to index (repeatable). Default: all rag_enabled departments.",
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help=(
            "Skip writing rag_documents registry rows (memory backend only). "
            "Incompatible with RAG_VECTOR_BACKEND=postgres."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-index every file, even when its content and pipeline are unchanged.",
    )
    args = parser.parse_args()
    settings = get_settings()
    if args.no_db and settings.rag_vector_backend == "postgres":
        print(
            "--no-db cannot be used with RAG_VECTOR_BACKEND=postgres "
            "(rag_chunks requires rag_documents FK).",
            file=sys.stderr,
        )
        return 2

    rag = build_rag_service(settings)

    db = SessionLocal()
    try:
        if args.departments:
            departments = list(args.departments)
        else:
            try:
                departments = sorted(department_service.list_rag_enabled_department_keys(db))
            except Exception:  # noqa: BLE001 — allow indexing without migrated DB
                departments = sorted(SEED_RAG_DEPARTMENT_KEYS)
        ensure_knowledge_tree(rag.documents_root, set(departments))
        registry_db = None if args.no_db else db
        failed = 0
        needs_conversion = 0
        for dept in departments:
            stats = rag.index_department(dept, db=registry_db, force=args.force)
            print(f"{dept}: {stats}")
            failed += stats.get("failed", 0)
            needs_conversion += stats.get("needs_conversion", 0)
    finally:
        db.close()
    if failed:
        print(f"{failed} document(s) failed to index; see the log above.", file=sys.stderr)
        return 1
    if needs_conversion:
        # Not an error: these PDFs are waiting for the converter, nothing was lost.
        print(
            f"{needs_conversion} PDF(s) were left unindexed because the page cache has no "
            f"complete entry for engine {settings.rag_pdf_engine!r}. Convert them, then run "
            "this script again:\n"
            f"  uv run --project tools/pdf_convert pdf-convert {settings.rag_documents_root} "
            f"--cache {settings.rag_page_cache_dir} --engine marker --mode fast",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
