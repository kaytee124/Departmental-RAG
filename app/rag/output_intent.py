"""Infer whether an Ask prompt wants plain text, a PDF, or a Word document.

Deterministic keyword heuristics only — no LLM call. Default is ``text``.
"""

from __future__ import annotations

import re
from typing import Literal

OutputKind = Literal["text", "pdf", "docx"]

_PDF_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\bpdf\b",
        r"\bas an? pdf\b",
        r"\bpdf (report|document|file|format|version)\b",
    )
]

_DOCX_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\bdocx?\b",
        r"\bword (doc|document|file|format|report|version)\b",
        r"\bms[- ]?word\b",
        r"\bmicrosoft word\b",
        r"\bas an? word\b",
    )
]

# Generic "report/document" wording with no explicit format → PDF.
_GENERIC_REPORT_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\b(generate|create|produce|write|prepare|draft|export|make|give me|send me)\b"
        r"[^.?!]{0,60}\b(report|document|write[- ]?up|memo|summary document|file)\b",
        r"\bdownloadable\b",
        r"\bas an? (formal |written |printable )?(report|document|write[- ]?up|memo)\b",
        r"\bin (report|document) (form|format)\b",
    )
]


def infer_output_kind(query: str) -> OutputKind:
    """Return ``docx`` or ``pdf`` when the wording asks for a file, else ``text``."""
    q = re.sub(r"\s+", " ", query.strip())
    if not q:
        return "text"
    if any(p.search(q) for p in _DOCX_PATTERNS):
        return "docx"
    if any(p.search(q) for p in _PDF_PATTERNS):
        return "pdf"
    if any(p.search(q) for p in _GENERIC_REPORT_PATTERNS):
        return "pdf"
    return "text"


CONTENT_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
