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

from app.core.config import get_settings
from app.core.constants import RAG_DEPARTMENTS
from app.db.session import SessionLocal
from app.rag.ingestion.indexer import ensure_knowledge_tree
from app.rag.service import build_rag_service


def main() -> int:
    parser = argparse.ArgumentParser(description="Index RAG Knowledge folders")
    parser.add_argument(
        "--department",
        action="append",
        dest="departments",
        help="Department to index (repeatable). Default: all RAG departments.",
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Skip writing rag_documents registry rows (vector index only).",
    )
    args = parser.parse_args()
    settings = get_settings()
    rag = build_rag_service(settings)
    ensure_knowledge_tree(rag.documents_root)
    departments = args.departments or sorted(RAG_DEPARTMENTS)
    db = None if args.no_db else SessionLocal()
    try:
        for dept in departments:
            if dept not in RAG_DEPARTMENTS:
                print(f"skip unknown/non-RAG department: {dept}", file=sys.stderr)
                continue
            stats = rag.index_department(dept, db=db)
            print(f"{dept}: {stats}")
    finally:
        if db is not None:
            db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
