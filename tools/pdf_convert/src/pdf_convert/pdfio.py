"""Thin wrapper over pypdfium2 for the parts every engine needs.

pypdfium2 (Apache-2.0 / BSD-3 bindings over PDFium) is used for page counting,
the ink check and rendering pages for the VLM, so the converter core does not
depend on PyMuPDF. PDFium is not thread-safe: call everything here from the
thread that opened the document.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from pdf_convert.quality import GateConfig, ink_fraction


class PdfFile:
    """An open PDF. Pages are addressed by 1-based page number."""

    def __init__(self, path: Path) -> None:
        import pypdfium2 as pdfium

        self.path = Path(path)
        self._doc = pdfium.PdfDocument(str(self.path))
        self.page_count = len(self._doc)

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def __enter__(self) -> PdfFile:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _render(self, page: int, scale: float, *, grayscale: bool) -> Any:
        if not 1 <= page <= self.page_count:
            raise IndexError(f"page {page} is outside 1..{self.page_count}")
        pdf_page = self._doc[page - 1]
        try:
            return pdf_page.render(scale=scale, grayscale=grayscale)
        finally:
            pdf_page.close()

    def has_ink(self, page: int, config: GateConfig) -> bool:
        """True when the rendered page shows anything besides its background."""
        bitmap = self._render(page, config.ink_scale, grayscale=True)
        try:
            return ink_fraction(bitmap.to_numpy(), config) >= config.ink_fraction
        finally:
            bitmap.close()

    def render_png(self, page: int, *, dpi: int = 150, max_side: int = 1800) -> bytes:
        """Render one page to PNG bytes, capping the longer side at ``max_side`` pixels."""
        return self.render_band_png(page, None, None, dpi=dpi, max_side=max_side)

    def page_size(self, page: int) -> tuple[float, float]:
        """Width and height of a page in points."""
        pdf_page = self._doc[page - 1]
        try:
            width, height = pdf_page.get_size()
        finally:
            pdf_page.close()
        return float(width), float(height)

    def render_gray(self, page: int, *, dpi: int = 100) -> Any:
        """One page as a 2-D array of grey levels (0 black, 255 white)."""
        bitmap = self._render(page, dpi / 72.0, grayscale=True)
        try:
            array = bitmap.to_numpy()
            return array[:, :, 0].copy() if array.ndim == 3 else array.copy()
        finally:
            bitmap.close()

    def render_band_png(
        self,
        page: int,
        top: float | None,
        bottom: float | None,
        *,
        dpi: int = 150,
        max_side: int = 1800,
    ) -> bytes:
        """The strip of a page between ``top`` and ``bottom`` (points from the top edge),
        at its full width, as PNG bytes. ``None`` for both gives the whole page."""
        pdf_page = self._doc[page - 1]
        try:
            width, height = pdf_page.get_size()
            upper = 0.0 if top is None else max(0.0, min(float(top), height))
            lower = height if bottom is None else max(upper, min(float(bottom), height))
            scale = dpi / 72.0
            longest = max(width, lower - upper) * scale
            if longest > max_side:
                scale *= max_side / longest
            # PDFium crops in page points: (left, bottom, right, top), each cut from its edge.
            bitmap = pdf_page.render(scale=scale, crop=(0, height - lower, 0, upper))
            try:
                image = bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            pdf_page.close()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=False)
        return buffer.getvalue()

    def picture_share(
        self, page: int, left: float, top: float, right: float, bottom: float
    ) -> float:
        """How much of a box (points from the top left corner) pictures on the page cover.

        Close to 1 for a figure that was pasted in as an image and for any part of a
        scanned page; 0 for a figure drawn as vector graphics.
        """
        import pypdfium2.raw as pdfium_raw

        area = max(0.0, right - left) * max(0.0, bottom - top)
        if area <= 0:
            return 0.0
        pdf_page = self._doc[page - 1]
        try:
            _width, height = pdf_page.get_size()
            covered = 0.0
            for item in pdf_page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
                x0, y0, x1, y1 = item.get_bounds()  # PDF coordinates: y grows upwards
                across = min(right, x1) - max(left, x0)
                down = min(bottom, height - y0) - max(top, height - y1)
                covered += max(0.0, across) * max(0.0, down)
        finally:
            pdf_page.close()
        return min(1.0, covered / area)

    def text_in_box(self, page: int, left: float, top: float, right: float, bottom: float) -> str:
        """The text layer inside a box given in points from the top left corner.

        Empty for a scanned page, and for a figure that is a picture.
        """
        pdf_page = self._doc[page - 1]
        try:
            _width, height = pdf_page.get_size()
            textpage = pdf_page.get_textpage()
            try:
                return textpage.get_text_bounded(
                    left=left, bottom=height - bottom, right=right, top=height - top
                )
            finally:
                textpage.close()
        finally:
            pdf_page.close()


def count_pages(path: Path) -> int:
    with PdfFile(path) as pdf:
        return pdf.page_count
