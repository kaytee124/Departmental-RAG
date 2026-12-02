"""Phase 5 unit tests: output-intent inference and narrative PDF/DOCX rendering."""

from __future__ import annotations

import io
import zipfile

import pytest
from app.rag.output_intent import CONTENT_TYPES, infer_output_kind
from app.rag.report_export import (
    NarrativeCitation,
    NarrativeReport,
    render_docx,
    render_pdf,
    render_report,
)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("How many annual leave days do employees get?", "text"),
        ("Summarise the leave policy", "text"),
        ("Write this up as a PDF report", "pdf"),
        ("Give me a pdf of the reconciliation policy", "pdf"),
        ("Please generate a report on our KYC obligations", "pdf"),
        ("Can I get a downloadable summary?", "pdf"),
        ("Give me a Word document explaining the control total mismatch", "docx"),
        ("Export this as docx", "docx"),
        ("Draft an MS Word write-up of the findings", "docx"),
        ("", "text"),
    ],
)
def test_infer_output_kind(query: str, expected: str) -> None:
    assert infer_output_kind(query) == expected


def test_docx_wins_when_both_mentioned() -> None:
    assert infer_output_kind("I want a Word document, not a PDF") == "docx"


def _report() -> NarrativeReport:
    return NarrativeReport(
        title="HR Knowledge Report",
        department="hr",
        question="Summarise our leave policy — as a PDF “report”.",
        body=(
            "## Leave policy\n\nEmployees receive **20 days** of annual leave per year.\n\n"
            "Unused leave may be carried over up to 5 days…"
        ),
        citations=[NarrativeCitation("leave_policy.md", "Employees receive 20 days...")],
        model="claude-mock-phase1",
        extra_sections=[("Run facts (Layer 1)", "Flag counts: {'DUPLICATE': 1}")],
    )


def test_render_pdf_produces_pdf_bytes() -> None:
    data = render_pdf(_report())
    assert data.startswith(b"%PDF")
    assert len(data) > 500


def test_render_docx_produces_docx_with_content() -> None:
    data = render_docx(_report())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "HR Knowledge Report" in xml
    assert "20 days" in xml
    assert "leave_policy.md" in xml
    assert "Run facts" in xml


def test_render_report_dispatch_and_content_types() -> None:
    assert render_report(_report(), "pdf").startswith(b"%PDF")
    assert render_report(_report(), "docx")[:2] == b"PK"
    with pytest.raises(ValueError):
        render_report(_report(), "xlsx")
    assert CONTENT_TYPES["pdf"] == "application/pdf"
    assert CONTENT_TYPES["docx"].endswith("wordprocessingml.document")
