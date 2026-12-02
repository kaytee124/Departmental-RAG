"""PyMuPDF engine (pymupdf4llm): the comparison arm.

Reads the text layer with PyMuPDF's layout analysis and writes Markdown. It can
OCR only when RapidOCR or Tesseract is installed; neither is a dependency of this
project, so image-only pages come back empty and are caught by the quality gate.

Licence: PyMuPDF and pymupdf4llm are AGPL-3.0, or commercial from Artifex.
"""

from __future__ import annotations

import contextlib
import io
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pdf_convert.engines.base import EngineUnavailable, PageOutput, package_versions


class PyMuPDFEngine:
    engine_id = "pymupdf"

    def __init__(self) -> None:
        self._doc: Any = None
        self._doc_path: Path | None = None
        self.model_load_seconds = 0.0

    def preflight(self) -> None:
        try:
            import pymupdf
            import pymupdf4llm
        except ImportError as exc:
            raise EngineUnavailable(f"pymupdf4llm is not installed: {exc}") from exc
        if self.model_load_seconds:
            return
        # The first conversion loads the layout model. Do that here, on a one-page
        # scratch document, so page timings do not carry a one-off start-up cost.
        started = time.perf_counter()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                scratch = pymupdf.open()
                scratch.new_page().insert_text((72, 72), "warm-up")
                pymupdf4llm.to_markdown(scratch, page_chunks=True, show_progress=False)
                scratch.close()
        except Exception:  # noqa: BLE001 - a failed warm-up only makes the first batch slower
            pass
        self.model_load_seconds = time.perf_counter() - started

    def versions(self) -> dict[str, str]:
        return package_versions("pymupdf", "pymupdf4llm", "pymupdf-layout")

    def _open(self, pdf_path: Path) -> Any:
        import pymupdf

        if self._doc is None or self._doc_path != pdf_path:
            self.close()
            self._doc = pymupdf.open(str(pdf_path))
            self._doc_path = pdf_path
        return self._doc

    def convert_pages(self, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
        import pymupdf4llm

        doc = self._open(pdf_path)
        started = time.perf_counter()
        # pymupdf4llm prints parser notices to stdout; keep our stdout clean.
        with contextlib.redirect_stdout(io.StringIO()):
            chunks = pymupdf4llm.to_markdown(
                doc,
                pages=[page - 1 for page in pages],
                page_chunks=True,
                header=False,
                footer=False,
                show_progress=False,
            )
        per_page = (time.perf_counter() - started) / max(len(pages), 1)

        by_page: dict[int, str] = {}
        for chunk in chunks:
            number = int(chunk["metadata"]["page_number"])
            by_page[number] = str(chunk.get("text") or "")
        return {
            page: PageOutput(markdown=by_page.get(page, ""), seconds=per_page) for page in pages
        }

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None
            self._doc_path = None
