"""Catalog Ask — inventory department Knowledge titles without passage RAG."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.rag.ingestion.indexer import STATUS_INDEXED, document_title, knowledge_dir
from app.rag.ingestion.page_source import SUPPORTED_SUFFIXES

# Inventory-style questions (starter prompt, list/show policies). Keep tight so
# narrow policy questions still go through hybrid retrieve.
_CATALOG_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:key|main|important|core)\s+polic(?:y|ies)\b",
        re.I,
    ),
    re.compile(
        r"\bwhat\s+(?:are\s+)?(?:the\s+)?(?:key|main|important)?\s*"
        r"polic(?:y|ies)\s+(?:should\s+i|do\s+i)\s+know\b",
        re.I,
    ),
    re.compile(
        r"\bwhat\s+(?:documents|policies|procedures)\s+"
        r"(?:(?:do\s+i|should\s+i)\s+know|are\s+available|do\s+we\s+have)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:list|show|browse)\s+(?:my\s+|our\s+|the\s+)?"
        r"(?:key\s+)?(?:policies|documents|procedures|knowledge)\b",
        re.I,
    ),
    re.compile(
        r"\bwhat(?:'s|\s+is)\s+in\s+(?:the\s+)?knowledge\s+(?:library|base|folder)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:which|what)\s+polic(?:y|ies)\s+(?:should\s+i|do\s+i)\s+know\b",
        re.I,
    ),
)


@dataclass(frozen=True)
class CatalogDocument:
    filename: str
    title: str


def is_catalog_query(query: str) -> bool:
    """True when the user wants an inventory of department Knowledge, not a policy answer."""
    q = " ".join(query.split())
    if len(q) < 8:
        return False
    return any(p.search(q) for p in _CATALOG_PATTERNS)


def list_department_documents(
    department_id: str,
    documents_root: Path,
    *,
    db: Session | None = None,
) -> list[CatalogDocument]:
    """Indexed Knowledge titles for a department (DB first, filesystem fallback)."""
    if db is not None:
        rows = (
            db.query(RagDocument)
            .filter(
                RagDocument.department_id == department_id,
                RagDocument.index_status == STATUS_INDEXED,
            )
            .order_by(RagDocument.filename)
            .all()
        )
        if rows:
            return [
                CatalogDocument(filename=row.filename, title=document_title(row.filename))
                for row in rows
            ]

    return _scan_knowledge_folder(documents_root, department_id)


def _scan_knowledge_folder(documents_root: Path, department_id: str) -> list[CatalogDocument]:
    root = knowledge_dir(documents_root, department_id)
    if not root.is_dir():
        return []
    docs: list[CatalogDocument] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        docs.append(CatalogDocument(filename=path.name, title=document_title(path.name)))
    return docs


def format_catalog_answer(department_id: str, docs: list[CatalogDocument]) -> str:
    """Deterministic Markdown inventory of Knowledge titles."""
    label = department_id.replace("_", " ").title()
    lines = [
        f"Here are the approved **{label}** Knowledge documents on file:",
        "",
    ]
    for doc in docs:
        lines.append(f"- **{doc.title}** (`{doc.filename}`)")
    lines.extend(
        [
            "",
            "Ask about a specific policy or procedure for details from that document.",
        ]
    )
    return "\n".join(lines)
