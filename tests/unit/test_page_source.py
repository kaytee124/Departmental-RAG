"""Page sources: whole-file formats, pypdf, and the converter's page cache."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.rag.ingestion.page_source import (
    NeedsConversion,
    Page,
    open_page_source,
    sha256_file,
)
from app.rag.ingestion.parser import parse_file
from fpdf import FPDF

from tests.fixtures.rag_page_cache import write_cache_entry, write_fake_pdf


def make_text_pdf(path: Path, pages: list[str]) -> Path:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    for text in pages:
        pdf.add_page()
        if text:
            pdf.multi_cell(0, 8, text)
    pdf.output(str(path))
    return path


def test_markdown_and_text_are_one_unpaged_page(tmp_path: Path) -> None:
    path = tmp_path / "policy.md"
    path.write_text("# Leave\n\nTwenty days per year.", encoding="utf-8")

    source = open_page_source(path)

    assert source.parser_id == "text"
    assert list(source.pages()) == [Page(None, "# Leave\n\nTwenty days per year.")]
    assert source.failed_pages == []


def test_empty_file_yields_nothing(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("  \n", encoding="utf-8")
    assert list(open_page_source(path).pages()) == []


def test_unsupported_suffix(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported document type"):
        open_page_source(tmp_path / "sheet.xlsx")


def test_pypdf_backend_yields_numbered_pages(tmp_path: Path) -> None:
    path = make_text_pdf(
        tmp_path / "doc.pdf",
        ["First page about annual leave.", "", "Third page about travel claims."],
    )

    source = open_page_source(path, pdf_backend="pypdf")
    pages = list(source.pages())

    assert source.parser_id == "pypdf"
    assert source.page_count == 3
    assert [p.number for p in pages] == [1, 3]  # the blank page yields nothing
    assert "annual leave" in pages[0].text
    assert "travel claims" in pages[1].text


def test_pypdf_pages_are_read_lazily(tmp_path: Path) -> None:
    path = make_text_pdf(tmp_path / "doc.pdf", [f"Page {n} text." for n in range(1, 6)])
    pages = open_page_source(path).pages()
    assert next(pages).number == 1  # no need to drain the document to get page 1


def test_parse_file_joins_pages(tmp_path: Path) -> None:
    path = make_text_pdf(tmp_path / "doc.pdf", ["Alpha page.", "Beta page."])
    text = parse_file(path)
    assert "Alpha page." in text and "Beta page." in text


# ---- page cache -------------------------------------------------------------------


def test_cache_backend_reads_converted_pages(tmp_path: Path) -> None:
    pdf = tmp_path / "report.pdf"
    digest = write_fake_pdf(pdf)
    cache = tmp_path / "cache"
    write_cache_entry(
        cache,
        digest,
        "marker-fast+ollama-qwen2.5vl-3b",
        {
            1: ("ok", "# Report\n\nIntroduction text."),
            2: ("empty", None),
            3: ("escalated", "Text the vision model read from a scan."),
            4: ("failed", None),
            5: ("failed", "Fig. 3"),  # a short readable fragment the converter kept
        },
    )

    source = open_page_source(
        pdf, pdf_backend="cache", cache_dir=cache, engine="marker-fast+ollama-qwen2.5vl-3b"
    )

    assert source.page_count == 5
    assert source.failed_pages == [4, 5]
    assert source.parser_id.startswith("cache:marker-fast+ollama-qwen2.5vl-3b:")
    assert [(p.number, p.text.strip()) for p in source.pages()] == [
        (1, "# Report\n\nIntroduction text."),
        (3, "Text the vision model read from a scan."),
        (5, "Fig. 3"),
    ]


def test_cache_parser_id_changes_when_pages_are_reconverted(tmp_path: Path) -> None:
    pdf = tmp_path / "report.pdf"
    digest = write_fake_pdf(pdf)
    cache = tmp_path / "cache"
    options = {"pdf_backend": "cache", "cache_dir": cache, "engine": "marker-fast"}

    write_cache_entry(cache, digest, "marker-fast", {1: ("ok", "Text."), 2: ("failed", None)})
    before = open_page_source(pdf, **options).parser_id
    assert open_page_source(pdf, **options).parser_id == before  # stable

    write_cache_entry(cache, digest, "marker-fast", {1: ("ok", "Text."), 2: ("ok", "Recovered.")})
    assert open_page_source(pdf, **options).parser_id != before


def test_unconverted_pdf_needs_conversion_and_is_not_parsed_with_pypdf(tmp_path: Path) -> None:
    # A real, readable PDF: pypdf could parse it, but the cache backend must not.
    pdf = make_text_pdf(tmp_path / "doc.pdf", ["Readable text layer."])

    with pytest.raises(NeedsConversion) as error:
        open_page_source(
            pdf, pdf_backend="cache", cache_dir=tmp_path / "cache", engine="marker-fast"
        )

    assert error.value.engine == "marker-fast"
    assert "no page cache entry" in error.value.reason


def test_incomplete_conversion_needs_conversion(tmp_path: Path) -> None:
    pdf = tmp_path / "big.pdf"
    digest = write_fake_pdf(pdf)
    cache = tmp_path / "cache"
    write_cache_entry(
        cache, digest, "marker-fast", {1: ("ok", "One."), 2: ("ok", "Two.")}, page_count=10
    )

    with pytest.raises(NeedsConversion, match="8 of 10 pages pending"):
        open_page_source(pdf, pdf_backend="cache", cache_dir=cache, engine="marker-fast")


def test_cache_of_another_engine_does_not_count(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    digest = write_fake_pdf(pdf)
    cache = tmp_path / "cache"
    write_cache_entry(cache, digest, "pymupdf", {1: ("ok", "Text.")})

    with pytest.raises(NeedsConversion):
        open_page_source(pdf, pdf_backend="cache", cache_dir=cache, engine="marker-fast")


def test_changed_pdf_needs_conversion_again(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    digest = write_fake_pdf(pdf, "v1")
    cache = tmp_path / "cache"
    write_cache_entry(cache, digest, "marker-fast", {1: ("ok", "Text.")})
    open_page_source(pdf, pdf_backend="cache", cache_dir=cache, engine="marker-fast")

    write_fake_pdf(pdf, "v2")  # new content, new hash, no cache entry yet
    assert sha256_file(pdf) != digest
    with pytest.raises(NeedsConversion):
        open_page_source(pdf, pdf_backend="cache", cache_dir=cache, engine="marker-fast")


def test_unknown_schema_and_damaged_entries(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    digest = write_fake_pdf(pdf)
    cache = tmp_path / "cache"
    options = {"pdf_backend": "cache", "cache_dir": cache, "engine": "marker-fast"}

    write_cache_entry(cache, digest, "marker-fast", {1: ("ok", "Text.")}, schema=2)
    with pytest.raises(NeedsConversion, match="schema"):
        open_page_source(pdf, **options)

    entry = write_cache_entry(cache, digest, "marker-fast", {1: ("ok", "Text.")})
    (entry / "pages" / "000001.md").unlink()
    with pytest.raises(NeedsConversion, match="damaged"):
        list(open_page_source(pdf, **options).pages())

    (entry / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(NeedsConversion, match="unreadable"):
        open_page_source(pdf, **options)


def test_cache_backend_requires_engine_and_directory(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    write_fake_pdf(pdf)
    with pytest.raises(ValueError, match="RAG_PDF_ENGINE"):
        open_page_source(pdf, pdf_backend="cache", cache_dir=tmp_path, engine="")
    with pytest.raises(ValueError, match="RAG_PAGE_CACHE_DIR"):
        open_page_source(pdf, pdf_backend="cache", cache_dir=None, engine="marker-fast")
    with pytest.raises(ValueError, match="RAG_PDF_BACKEND"):
        open_page_source(pdf, pdf_backend="cascade", cache_dir=tmp_path, engine="marker-fast")
