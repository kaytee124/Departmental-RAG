#!/usr/bin/env python3
"""Index department Knowledge folders into the RAG vector store.

Re-index whenever RAG_EMBEDDER_MODE or RAG_ST_MODEL changes — vectors are
not compatible across embedding providers.

Usage:
  uv run python scripts/index_rag_knowledge.py
  uv run python scripts/index_rag_knowledge.py --department hr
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
        for dept in departments:
            stats = rag.index_department(dept, db=registry_db)
            print(f"{dept}: {stats}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
