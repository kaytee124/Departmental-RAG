"""Page-by-page text for the indexer.

``open_page_source`` returns an object that yields ``Page(number, text)`` for one
knowledge file, one page at a time, so a 10,000-page PDF is never held in memory
as a single string.

PDF backends (``RAG_PDF_BACKEND``):

``pypdf``
    Read the text layer in-process. No OCR and no layout analysis, but it has no
    extra dependencies, so it is what CI and the API image use.

``cache``
    Read the per-page Markdown that ``tools/pdf_convert`` wrote (Marker, with an
    optional VLM for pages Marker could not read). The converter runs in its own
    environment because its models and PyMuPDF carry licence terms that must not
    leak into the API image; this module only reads the files it leaves behind:

        <cache_dir>/<sha256 of the PDF>/<engine_id>/manifest.json
        <cache_dir>/<sha256 of the PDF>/<engine_id>/pages/000001.md

    A PDF without a complete cache entry raises ``NeedsConversion``. The indexer
    reports it and leaves it unindexed; it is never parsed with pypdf instead,
    because a silently weaker parse is worse than a visible gap.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger("app.rag.ingestion")

SUPPORTED_SUFFIXES = {".txt", ".md", ".pdf", ".docx"}

# Must match tools/pdf_convert/src/pdf_convert/cache.py.
CACHE_SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
PAGES_DIR = "pages"
_TEXT_STATUSES = {"ok", "escalated"}


class NeedsConversion(Exception):
    """The page cache has no complete entry for this PDF and engine."""

    def __init__(self, path: Path, engine: str, reason: str) -> None:
        super().__init__(f"{path.name}: {reason}")
        self.path = path
        self.engine = engine
        self.reason = reason


@dataclass(frozen=True)
class Page:
    number: int | None  # 1-based; None for formats without pages (md, txt, docx)
    text: str


@dataclass
class PageSource:
    """Lazily yields the pages of one document.

    ``parser_id`` identifies how the text was produced and is part of the index
    fingerprint: a document is re-indexed when it changes. ``failed_pages`` lists
    pages whose text could not be recovered; for the pypdf backend it fills in
    while ``pages()`` is being consumed.
    """

    path: Path
    parser_id: str
    page_count: int | None = None
    failed_pages: list[int] = field(default_factory=list)

    def pages(self) -> Iterator[Page]:  # pragma: no cover - overridden
        raise NotImplementedError


class _WholeFileSource(PageSource):
    """Markdown, plain text and DOCX: one unpaged block of text."""

    def pages(self) -> Iterator[Page]:
        suffix = self.path.suffix.lower()
        if suffix == ".docx":
            text = _read_docx(self.path)
        else:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        if text.strip():
            yield Page(None, text)


class _PypdfSource(PageSource):
    def pages(self) -> Iterator[Page]:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("pypdf is required to parse PDF knowledge files") from exc

        reader = PdfReader(str(self.path))
        self.page_count = len(reader.pages)
        for number in range(1, self.page_count + 1):
            try:
                text = reader.pages[number - 1].extract_text() or ""
            except Exception:  # noqa: BLE001 - one unreadable page must not lose the file
                logger.warning(
                    "pypdf could not read a page",
                    extra={"path": str(self.path), "page": number},
                    exc_info=True,
                )
                self.failed_pages.append(number)
                continue
            if text.strip():
                yield Page(number, text)


class _CacheSource(PageSource):
    def __init__(self, path: Path, entry: Path, manifest: dict[str, Any]) -> None:
        pages: dict[str, dict[str, Any]] = manifest["pages"]
        digest = hashlib.sha256()
        for key in sorted(pages, key=int):
            record = pages[key]
            digest.update(
                f"{key}:{record.get('status')}:{record.get('engine')}:{record.get('chars')};".encode()
            )
        engine_id = str(manifest["engine"]["id"])
        super().__init__(
            path=path,
            parser_id=f"cache:{engine_id}:{digest.hexdigest()[:16]}",
            page_count=int(manifest["source"]["page_count"]),
            failed_pages=sorted(int(k) for k, r in pages.items() if r.get("status") == "failed"),
        )
        self._entry = entry
        self._records = pages

    def pages(self) -> Iterator[Page]:
        for number in range(1, (self.page_count or 0) + 1):
            record = self._records[str(number)]
            page_file = self._entry / PAGES_DIR / f"{number:06d}.md"
            if record.get("status") in _TEXT_STATUSES:
                if not page_file.is_file():
                    raise NeedsConversion(
                        self.path,
                        str(self._entry.name),
                        f"cache entry is damaged: {page_file.name} is missing; "
                        "re-run pdf-convert with --force",
                    )
            elif not page_file.is_file():
                # "empty" pages have no text; "failed" pages only keep a file when
                # the converter saved a short but readable fragment.
                continue
            text = page_file.read_text(encoding="utf-8")
            if text.strip():
                yield Page(number, text)


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(chunk_size):
            digest.update(block)
    return digest.hexdigest()


def cache_entry_dir(cache_dir: Path, sha256: str, engine: str) -> Path:
    return Path(cache_dir) / sha256 / engine


def _load_cache_manifest(path: Path, entry: Path, sha256: str, engine: str) -> dict[str, Any]:
    manifest_path = entry / MANIFEST_NAME
    if not manifest_path.is_file():
        raise NeedsConversion(path, engine, f"no page cache entry for engine {engine!r}")
    try:
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise NeedsConversion(path, engine, f"page cache manifest is unreadable: {exc}") from exc

    if manifest.get("schema") != CACHE_SCHEMA_VERSION:
        raise NeedsConversion(
            path, engine, f"page cache schema {manifest.get('schema')!r} is not supported"
        )
    source = manifest.get("source") or {}
    if source.get("sha256") != sha256:
        raise NeedsConversion(path, engine, "page cache entry belongs to a different file")
    page_count = int(source.get("page_count") or 0)
    pages = manifest.get("pages") or {}
    pending = sum(1 for number in range(1, page_count + 1) if str(number) not in pages)
    if pending:
        raise NeedsConversion(
            path, engine, f"conversion is incomplete: {pending} of {page_count} pages pending"
        )
    return manifest


def open_page_source(
    path: Path,
    *,
    pdf_backend: str = "pypdf",
    cache_dir: Path | str | None = None,
    engine: str = "",
    sha256: str | None = None,
) -> PageSource:
    """Choose how to read ``path``. Raises ``NeedsConversion`` for an unconverted PDF."""
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return _WholeFileSource(path=path, parser_id="text")
    if suffix == ".docx":
        return _WholeFileSource(path=path, parser_id="docx")
    if suffix != ".pdf":
        raise ValueError(f"Unsupported document type: {suffix}")

    backend = (pdf_backend or "pypdf").strip().lower()
    if backend == "pypdf":
        return _PypdfSource(path=path, parser_id="pypdf")
    if backend != "cache":
        raise ValueError(f"Unsupported RAG_PDF_BACKEND={pdf_backend!r}; use cache|pypdf")
    if not engine:
        raise ValueError("RAG_PDF_BACKEND=cache needs RAG_PDF_ENGINE (e.g. marker-fast)")
    if cache_dir is None:
        raise ValueError("RAG_PDF_BACKEND=cache needs RAG_PAGE_CACHE_DIR")

    digest = sha256 or sha256_file(path)
    entry = cache_entry_dir(Path(cache_dir), digest, engine)
    manifest = _load_cache_manifest(path, entry, digest, engine)
    return _CacheSource(path, entry, manifest)


def _read_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("python-docx is required to parse DOCX knowledge files") from exc
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
