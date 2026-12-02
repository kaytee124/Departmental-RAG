"""Build a page-cache entry the way ``tools/pdf_convert`` writes it.

The converter lives in its own environment and cannot be imported here; these
helpers reproduce its on-disk contract (see ``app/rag/ingestion/page_source.py``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def write_fake_pdf(path: Path, marker: str = "pdf") -> str:
    """Write a file with a .pdf name and return its sha256. The cache backend never parses it."""
    data = f"%PDF-1.7 fixture {marker}".encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def write_cache_entry(
    cache_dir: Path,
    sha256: str,
    engine: str,
    pages: dict[int, tuple[str, str | None]],
    *,
    page_count: int | None = None,
    schema: int = 1,
    filename: str = "doc.pdf",
) -> Path:
    """``pages`` maps page number to ``(status, markdown or None)``."""
    entry = cache_dir / sha256 / engine
    (entry / "pages").mkdir(parents=True, exist_ok=True)
    records = {}
    for number, (status, markdown) in pages.items():
        chars = 0
        if markdown is not None:
            (entry / "pages" / f"{number:06d}.md").write_text(
                markdown + "\n", encoding="utf-8", newline="\n"
            )
            chars = len(markdown) + 1
        records[str(number)] = {
            "status": status,
            "engine": engine.split("+")[-1] if status == "escalated" else engine.split("+")[0],
            "seconds": 0.1,
            "chars": chars,
        }
    total = page_count if page_count is not None else max(pages, default=0)
    manifest = {
        "schema": schema,
        "source": {
            "sha256": sha256,
            "filename": filename,
            "size_bytes": 1,
            "page_count": total,
        },
        "engine": {"id": engine, "primary": engine.split("+")[0], "vlm": None, "versions": {}},
        "gate": {},
        "complete": len(records) == total,
        "totals": {},
        "runs": [],
        "pages": records,
    }
    (entry / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return entry
