"""On-disk page cache: the only contract between this tool and the backend.

Layout::

    <cache_root>/<sha256 of the PDF>/<engine_id>/
        manifest.json
        pages/000001.md        1-based page numbers, UTF-8, "\\n" line endings

``manifest.json`` records every page that has been attempted, with its status,
the engine that produced the text, the time spent and the character count. It is
rewritten after every batch, so a killed run resumes at the first page that has
no record. A page is never dropped silently: a page whose content could not be
recovered stays in the manifest as ``failed`` with the reason.

The backend reads this layout in ``app/rag/ingestion/page_source.py``. Change
``SCHEMA_VERSION`` when the layout changes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
PAGES_DIR = "pages"

STATUS_OK = "ok"  # primary engine output accepted
STATUS_ESCALATED = "escalated"  # quality gate tripped, VLM output used
STATUS_FAILED = "failed"  # content could not be recovered (reason in `error`)
STATUS_EMPTY = "empty"  # nothing to read: blank page, or the VLM found no text
STATUSES = (STATUS_OK, STATUS_ESCALATED, STATUS_FAILED, STATUS_EMPTY)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(chunk_size):
            digest.update(block)
    return digest.hexdigest()


def engine_slug(text: str) -> str:
    """Make an engine or model name safe as a directory name on every OS."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "engine"


def page_filename(page: int) -> str:
    return f"{page:06d}.md"


def normalise_markdown(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned + "\n" if cleaned else ""


def _replace_with_retry(tmp: Path, target: Path) -> None:
    # On Windows the target can be held open for a moment by an indexer or a
    # virus scanner; os.replace then raises PermissionError.
    for attempt in range(8):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.05 * (attempt + 1))


def atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    _replace_with_retry(tmp, path)


@dataclass
class PageRecord:
    status: str
    engine: str
    seconds: float = 0.0
    chars: int = 0
    gate: str | None = None  # why the quality gate tripped: no_text | low_text | garbled
    error: str | None = None
    note: str | None = None
    # What a vision model was asked about this page, when the run had one for figures
    # or tables: how many regions or tables, how many it described or corrected, how
    # many requests failed and why. Absent when there was nothing to ask about.
    figures: dict[str, Any] | None = None
    tables: dict[str, Any] | None = None

    @property
    def failed_requests(self) -> int:
        """Figure and table requests on this page that failed; the page text is still there."""
        return sum(int((part or {}).get("failed", 0)) for part in (self.figures, self.tables))

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "engine": self.engine,
            "seconds": round(self.seconds, 4),
            "chars": self.chars,
        }
        for key in ("gate", "error", "note", "figures", "tables"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PageRecord:
        return cls(
            status=str(data["status"]),
            engine=str(data.get("engine", "")),
            seconds=float(data.get("seconds", 0.0)),
            chars=int(data.get("chars", 0)),
            gate=data.get("gate"),
            error=data.get("error"),
            note=data.get("note"),
            figures=data.get("figures"),
            tables=data.get("tables"),
        )


@dataclass
class Manifest:
    source: dict[str, Any]  # sha256, filename, size_bytes, page_count
    engine: dict[str, Any]  # id, primary, vlm, versions
    gate: dict[str, Any] = field(default_factory=dict)
    pages: dict[int, PageRecord] = field(default_factory=dict)
    runs: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @property
    def page_count(self) -> int:
        return int(self.source["page_count"])

    @property
    def complete(self) -> bool:
        """Every page has been attempted. Failed pages count as attempted."""
        return all(page in self.pages for page in range(1, self.page_count + 1))

    def pending_pages(self, *, retry_failed: bool = False) -> list[int]:
        """Pages without a record; with ``retry_failed`` also failed pages and pages
        on which a figure or table request failed."""
        pending = []
        for page in range(1, self.page_count + 1):
            record = self.pages.get(page)
            if record is None or (
                retry_failed and (record.status == STATUS_FAILED or record.failed_requests)
            ):
                pending.append(page)
        return pending

    def pages_with_status(self, status: str) -> list[int]:
        return sorted(p for p, record in self.pages.items() if record.status == status)

    def pages_with_failed_requests(self) -> list[int]:
        return sorted(p for p, record in self.pages.items() if record.failed_requests)

    def request_totals(self, part: str) -> dict[str, int]:
        """Sums over all pages of the counts kept under ``figures`` or ``tables``."""
        totals: dict[str, int] = {}
        for record in self.pages.values():
            for key, value in (getattr(record, part) or {}).items():
                if isinstance(value, int) and not isinstance(value, bool):
                    totals[key] = totals.get(key, 0) + value
        return totals

    def totals(self) -> dict[str, int]:
        totals = {status: 0 for status in STATUSES}
        for record in self.pages.values():
            totals[record.status] = totals.get(record.status, 0) + 1
        totals["pending"] = self.page_count - len(self.pages)
        return totals

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "source": self.source,
            "engine": self.engine,
            "gate": self.gate,
            "complete": self.complete,
            "totals": self.totals(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "runs": self.runs,
            "pages": {str(page): self.pages[page].to_json() for page in sorted(self.pages)},
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Manifest:
        if data.get("schema") != SCHEMA_VERSION:
            raise ValueError(f"unsupported manifest schema {data.get('schema')!r}")
        return cls(
            source=dict(data["source"]),
            engine=dict(data["engine"]),
            gate=dict(data.get("gate", {})),
            pages={int(k): PageRecord.from_json(v) for k, v in data.get("pages", {}).items()},
            runs=list(data.get("runs", [])),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


class PageCache:
    """One cache entry: a PDF (by content hash) converted by one engine."""

    def __init__(self, root: Path, sha256: str, engine_id: str) -> None:
        self.root = Path(root)
        self.sha256 = sha256
        self.engine_id = engine_id
        self.dir = self.root / sha256 / engine_id
        self.pages_dir = self.dir / PAGES_DIR
        self.manifest_path = self.dir / MANIFEST_NAME

    def exists(self) -> bool:
        return self.manifest_path.is_file()

    def load(self) -> Manifest | None:
        if not self.manifest_path.is_file():
            return None
        with open(self.manifest_path, encoding="utf-8") as handle:
            return Manifest.from_json(json.load(handle))

    def save(self, manifest: Manifest) -> None:
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        manifest.updated_at = now_iso()
        atomic_write_text(
            self.manifest_path,
            json.dumps(manifest.to_json(), indent=1, ensure_ascii=False) + "\n",
        )

    def page_path(self, page: int) -> Path:
        return self.pages_dir / page_filename(page)

    def write_page(self, page: int, markdown: str) -> int:
        """Store one page and return the number of characters written."""
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        text = normalise_markdown(markdown)
        atomic_write_text(self.page_path(page), text)
        return len(text)

    def read_page(self, page: int) -> str:
        path = self.page_path(page)
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")

    def remove_page(self, page: int) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.page_path(page).unlink()

    def clear(self) -> None:
        """Delete this cache entry (used by ``--force``)."""
        if self.dir.is_dir():
            shutil.rmtree(self.dir)
