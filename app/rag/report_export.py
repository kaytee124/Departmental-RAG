"""Render a grounded Ask answer into a narrative PDF or DOCX (bytes)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class NarrativeCitation:
    source: str
    snippet: str = ""


@dataclass
class NarrativeReport:
    title: str
    department: str
    question: str
    body: str
    citations: list[NarrativeCitation] = field(default_factory=list)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    model: str | None = None
    extra_sections: list[tuple[str, str]] = field(default_factory=list)


_LATIN1_MAP = str.maketrans(
    {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u2022": "*",
        "\u00a0": " ",
    }
)


def _latin1_safe(text: str) -> str:
    return text.translate(_LATIN1_MAP).encode("latin-1", errors="replace").decode("latin-1")


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def _strip_md(line: str) -> str:
    line = re.sub(r"^#{1,6}\s*", "", line)
    line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
    line = re.sub(r"`(.+?)`", r"\1", line)
    return line


def _footer_meta(report: NarrativeReport) -> str:
    stamp = report.generated_at.strftime("%Y-%m-%d %H:%M UTC")
    model = f" | Model: {report.model}" if report.model else ""
    return f"Department: {report.department} | Generated: {stamp}{model}"


def render_docx(report: NarrativeReport) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading(report.title, level=1)
    doc.add_paragraph(_footer_meta(report))
    doc.add_heading("Question", level=2)
    doc.add_paragraph(report.question)
    doc.add_heading("Response", level=2)
    for para in _paragraphs(report.body):
        lines = [_strip_md(ln) for ln in para.splitlines()]
        doc.add_paragraph("\n".join(lines))
    for heading, content in report.extra_sections:
        doc.add_heading(heading, level=2)
        for para in _paragraphs(content):
            doc.add_paragraph(para)
    doc.add_heading("Sources", level=2)
    if report.citations:
        for i, c in enumerate(report.citations, start=1):
            text = f"[{i}] {c.source}"
            if c.snippet:
                text += f" - {c.snippet}"
            doc.add_paragraph(text)
    else:
        doc.add_paragraph("No source passages were cited.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def render_pdf(report: NarrativeReport) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(width, 9, _latin1_safe(report.title))
    pdf.set_font("Helvetica", "", 9)
    pdf.multi_cell(width, 5, _latin1_safe(_footer_meta(report)))
    pdf.ln(3)

    def section(title: str) -> None:
        pdf.set_font("Helvetica", "B", 12)
        pdf.multi_cell(width, 7, _latin1_safe(title))
        pdf.set_font("Helvetica", "", 11)

    section("Question")
    pdf.multi_cell(width, 6, _latin1_safe(report.question))
    pdf.ln(2)

    section("Response")
    for para in _paragraphs(report.body):
        lines = [_strip_md(ln) for ln in para.splitlines()]
        pdf.multi_cell(width, 6, _latin1_safe("\n".join(lines)))
        pdf.ln(1)

    for heading, content in report.extra_sections:
        pdf.ln(2)
        section(heading)
        for para in _paragraphs(content):
            pdf.multi_cell(width, 6, _latin1_safe(para))
            pdf.ln(1)

    pdf.ln(2)
    section("Sources")
    if report.citations:
        pdf.set_font("Helvetica", "", 9)
        for i, c in enumerate(report.citations, start=1):
            text = f"[{i}] {c.source}"
            if c.snippet:
                text += f" - {c.snippet}"
            pdf.multi_cell(width, 5, _latin1_safe(text))
    else:
        pdf.multi_cell(width, 6, "No source passages were cited.")

    output = pdf.output()
    return bytes(output)


def render_report(report: NarrativeReport, kind: str) -> bytes:
    if kind == "pdf":
        return render_pdf(report)
    if kind == "docx":
        return render_docx(report)
    raise ValueError(f"Unsupported narrative output kind: {kind!r}")
