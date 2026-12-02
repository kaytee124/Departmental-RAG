"""Quality gate heuristics and the ink check."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from fakes import BLANK, SCAN, TEXT, make_pdf
from pdf_convert.pdfio import PdfFile, count_pages
from pdf_convert.quality import (
    GATE_GARBLED,
    GATE_LOW_TEXT,
    GATE_NO_TEXT,
    GateConfig,
    assess,
    garbled_score,
    ink_fraction,
    visible_chars,
)

PROSE = (
    "The reconciliation engine compares the settlement file with the ledger and reports "
    "every transaction that is missing on either side, together with the amount in dispute."
)

TABLE = """| Region | Q1 | Q2 | Q3 |
|--------|----|----|----|
| North  | 12 | 15 | 11 |
| South  | 9  | 14 | 13 |
| West   | 21 | 19 | 25 |
"""


def test_visible_chars_ignores_whitespace_images_and_html() -> None:
    assert visible_chars("  \n\t ") == 0
    assert visible_chars("![](_page_0_Picture_1.jpeg)\n\n<br>") == 0
    assert visible_chars("a b\nc") == 3


def test_clean_text_passes() -> None:
    config = GateConfig()
    assert assess(PROSE, config) is None
    assert assess(TABLE, config) is None
    assert (
        assess("## 4.2 Müşteri hesapları — özet\n\nToplam tutar 1.250,00 TL olarak ödendi.", config)
        is None
    )
    assert garbled_score(PROSE) < 0.1
    assert garbled_score(TABLE) < 0.1


def test_non_latin_text_is_not_called_garbled() -> None:
    arabic = "هذا النص يصف سياسة التسوية المالية للشركة ويشرح كيفية معالجة الفروقات بين السجلات"
    assert assess(arabic, GateConfig()) is None


def test_gate_reasons() -> None:
    config = GateConfig()
    assert assess("", config) == GATE_NO_TEXT
    assert assess("![](image.png)", config) == GATE_NO_TEXT
    assert assess("Figure 3", config) == GATE_LOW_TEXT
    assert assess("\ufffd" * 80, config) == GATE_GARBLED
    assert assess("(cid:31)(cid:12)(cid:7)" * 20, config) == GATE_GARBLED
    assert assess("\ue000\ue001\ue002\ue003" * 20, config) == GATE_GARBLED  # private-use glyphs
    assert assess("}{ ~^ %$ @@ ]] ;; ?? !! (( )) ~~ ^^ %% $$ @@ ;; ]] [[", config) == GATE_GARBLED
    # A broken font map: letters, but none of the "words" can be words.
    assert assess("xkcd wrtz bcdf ghjk lmnp qrst vwxz bcdf ghjk lmnp qrst", config) == GATE_GARBLED


def test_mostly_readable_text_with_a_few_bad_glyphs_passes() -> None:
    assert assess(PROSE + " \ufffd\ufffd", GateConfig()) is None


def test_dot_leaders_and_rules_are_not_garbled() -> None:
    # Found on the real PRD: a table of contents is mostly dot leaders.
    toc = "\n".join(f"{n}. Section title number {n} {'.' * 110} {n + 3}" for n in range(1, 30))
    assert garbled_score(toc) < 0.2
    assert assess(toc, GateConfig()) is None
    form = "Name: ______________________  Date: ____________\n\n" + "- - - - - - - - - - " * 5
    assert assess(form + "\nSigned by the account holder", GateConfig()) is None


def test_ink_check_ignores_running_header_and_footer() -> None:
    # Found on the real PRD: a blank page that only carries header and footer.
    config = GateConfig()
    page = np.full((400, 300), 255, dtype=np.uint8)
    page[14:18, 30:270] = 0  # header text and rule, inside the top margin
    page[380:384, 30:270] = 0  # footer
    assert ink_fraction(page, config) == 0.0

    page[200:204, 30:270] = 0  # a line in the body
    assert ink_fraction(page, config) > config.ink_fraction


def test_ink_fraction_on_arrays() -> None:
    config = GateConfig()
    white = np.full((100, 80), 255, dtype=np.uint8)
    assert ink_fraction(white, config) == 0.0

    inked = white.copy()
    inked[10:20, 10:60] = 0  # a black bar
    assert ink_fraction(inked, config) > config.ink_fraction

    dark_page = np.full((100, 80), 20, dtype=np.uint8)  # light text on a dark slide
    dark_page[10:20, 10:60] = 240
    assert ink_fraction(dark_page, config) > config.ink_fraction

    grey_paper = np.full((100, 80), 215, dtype=np.uint8)  # an empty scanned sheet
    assert ink_fraction(grey_paper, config) == 0.0


def test_ink_check_on_real_pages(tmp_path: Path) -> None:
    pdf_path = make_pdf(tmp_path / "doc.pdf", [TEXT, BLANK, SCAN])
    assert count_pages(pdf_path) == 3
    config = GateConfig()
    with PdfFile(pdf_path) as pdf:
        assert pdf.has_ink(1, config) is True
        assert pdf.has_ink(2, config) is False
        assert pdf.has_ink(3, config) is True
        png = pdf.render_png(3, dpi=72)
    assert png.startswith(b"\x89PNG")
