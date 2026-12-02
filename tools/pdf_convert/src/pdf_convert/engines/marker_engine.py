"""Marker engine (marker-pdf 2.x).

``fast`` runs on CPU: PDF text layer where it is trustworthy, ONNX layout and
ONNX OCR otherwise. ``balanced`` additionally sends scans, hard tables and math
to Marker's small VLM, served by a local inference server that Marker starts
itself (vLLM in Docker on NVIDIA GPUs, llama.cpp elsewhere). That server is
started before the first page, and a server that cannot start stops the run.

Models are loaded once per process and reused for every batch; only the cheap
``PdfConverter`` object is rebuilt per batch because it carries the page range.

Running headers and footers: Marker removes the blocks its layout model labels
as page header or footer. Marker 2.2 additionally removes, by position alone,
any short block (up to two lines and 150 characters) that is the lowest text in
the bottom 13 % of a page or the highest in the top 8 %. A short closing
paragraph at the foot of a page or column matches that rule, so body text is
lost without any trace. The positional rule is therefore off here unless
``positional_margins`` is set: text that only looks like a footer is kept.

Numbers: Marker looks for lines that hold a formula and reads those from the
page image, on pages with a text layer too. Now and then it takes a number in
an ordinary sentence for a formula and writes it digit by digit, ``$3 7$`` for
37. ``plain_numbers`` turns such a span back into the number, see there.

Figures: mode ``fast`` does not recognise a chart or a diagram as a figure. Its
layout step calls the region a table or text, so the output holds fragments of
the figure's labels, with numbers cut short, and Marker's own figure
description step never runs. With ``figures`` set, this engine finds the drawn
regions of each page itself, has a vision model describe them
(``pdf_convert.figure_pass``), takes Marker's fragments of a described figure
out of the page and adds the labelled description instead. ``table_model``
switches on Marker's table check with the same kind of model (``marker_llm``):
mode ``fast`` writes a table one row per printed line, and the check puts the
rows of such a table back together. Without either, pages are converted
exactly as before.

Licence: the code of marker-pdf, surya-ocr and indra-ocr is Apache-2.0. The
model weights are not: the Indra OCR weights that ``fast`` uses are under a
modified OpenRAIL-M licence (free for research, personal use and startups under
$20M in funding/revenue, and not for a service competing with Datalab's API);
the Surya weights that ``balanced`` adds are free for research, personal use
and startups under $5M. Anything larger needs a commercial licence from Datalab
(wording from the READMEs of marker-pdf 2.2.0, indra-ocr 1.1.2, surya-ocr 0.23.0).
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pdf_convert.cache import engine_slug
from pdf_convert.engines.base import EngineUnavailable, PageOutput, package_versions

if TYPE_CHECKING:
    from pdf_convert.figure_pass import FigureReader, FigureResult
    from pdf_convert.figure_regions import Region

MODES = ("fast", "balanced")
# A block of Marker's that lies this far inside a described figure is part of it.
INSIDE_FIGURE = 0.6
# ... unless it holds this many words that the description does not have: then it
# is text of the page, and stays. Set from one run over a 194-page test set, so
# from few cases: on a page with a real figure Marker's fragments came to three
# such words at most ("budg", "rchase", "orde"), a chart title the model left out
# to five, and the footnotes of two pages that a model took for a figure to more
# than thirty each.
UNRESTATED_WORDS = 4
# A short block next to a described figure whose words are nearly all in the
# description is a label of the figure that Marker read as a paragraph.
LABEL_OVERLAP = 0.8
_CAPTION = re.compile(r"^\s*(figure|fig\.?|table|chart|diagram)\s+[\dA-Z]", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")

# Marker's paginated Markdown puts this line before every page:
#   "{<0-based page index>}" followed by 48 dashes.
_PAGE_MARKER = re.compile(r"(?m)^\{(\d+)\}-{48}[ \t]*\n?")


def split_paginated_markdown(markdown: str) -> dict[int, str]:
    """Split Marker's paginated output into ``{1-based page number: markdown}``."""
    pages: dict[int, str] = {}
    matches = list(_PAGE_MARKER.finditer(markdown))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        pages[int(match.group(1)) + 1] = markdown[match.end() : end].strip()
    return pages


# An inline formula that holds nothing but digits and number punctuation.
_NUMBER_BODY = r"\d(?:[\d ,.]*\d)?"
# Inline math is written " $...$ ": Marker puts a space on each side, next to
# whatever the sentence already had. Of two spaces one goes, and so does a lone
# space after an opening bracket or before closing punctuation. A single space
# between words stays: in a heading it is all that is left of both.
_INLINE_NUMBER = re.compile(
    rf"(?:(?<=[ (\[]) )?(?<![^ ])\$({_NUMBER_BODY})\$(?![^ ])(?: (?=[ .,;:!?%)\]]))?"
)
# In a table the formula can arrive as cell text, which Marker escapes: "\$...\$".
# Outside a table an escaped dollar sign is always one of the document's own.
_CELL_NUMBER = re.compile(rf"(?<![^ |])\\\$({_NUMBER_BODY})\\\$(?![^ |])")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_FENCE = re.compile(r"\s*(```|~~~)")


def plain_numbers(markdown: str) -> str:
    """Write an inline formula that holds only a number as that number.

    Marker's formula reader sometimes takes a number in ordinary text for math
    and spells it out: ``37`` comes back as ``$3 7$`` and ``7,417`` in a table
    cell as ``\\$7 , 4 1 7\\$``. The text then no longer contains the number, so
    a search for it finds nothing. White space carries no meaning inside a
    formula, so the number is what the markup says.

    Only a span that reads as one well-formed number is rewritten. ``$1, 2, 3$``,
    ``$x = 5$``, display math and fenced code are left as Marker wrote them.
    """

    def number(match: re.Match[str]) -> str:
        value = re.sub(r"\s+", "", match.group(1))
        return value if _NUMBER.fullmatch(value) else match.group(0)

    lines: list[str] = []
    fence = ""
    for line in markdown.split("\n"):
        marker = _FENCE.match(line)
        if marker and not fence:
            fence = marker.group(1)
        elif marker and marker.group(1) == fence:
            fence = ""
        elif not fence and "$" in line:
            line = _INLINE_NUMBER.sub(number, line)
            if line.lstrip().startswith("|"):
                line = _CELL_NUMBER.sub(number, line)
        lines.append(line)
    return "\n".join(lines)


def _start_vlm_server(models: dict[str, Any]) -> None:
    """Start Marker's VLM server, or attach to a running one, before any page.

    Left to the first page that needs it, a server that cannot start is not an
    error for Marker: every call waits out the start-up timeout (ten minutes by
    default) and the page is then read with the CPU OCR instead. The cache would
    hold ``fast`` output under the ``balanced`` engine id, so the run stops here.
    """
    manager = models.get("inference_manager")
    if manager is None:
        raise EngineUnavailable(
            "this Marker version does not expose its VLM server (no 'inference_manager'); "
            "mode 'balanced' cannot be checked, use mode 'fast'"
        )
    try:
        manager.start()
    except Exception as exc:  # noqa: BLE001 - whatever stops the server stops the run
        raise EngineUnavailable(
            "Marker's VLM server for mode 'balanced' could not be started "
            f"({type(exc).__name__}): {_head_and_tail(str(exc))}"
        ) from exc


def _head_and_tail(message: str, tail_lines: int = 12) -> str:
    """First line of a long error plus its last lines: the server log ends with the cause."""
    lines = [line for line in message.splitlines() if line.strip()]
    if len(lines) <= tail_lines + 1:
        return "\n".join(lines)
    return "\n".join([lines[0], "...", *lines[-tail_lines:]])


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _block_box(block: Any, scale: float) -> tuple[float, float, float, float]:
    """A Marker block's box in points from the top left corner of the page."""
    left, top, right, bottom = block.polygon.bbox
    return left * scale, top * scale, right * scale, bottom * scale


def has_table_block(document: Any, page: Any, region: Region, scale: float) -> bool:
    """Marker has a table of at least three rows and two columns where ``region`` is."""
    from marker.schema import BlockTypes

    kinds = (BlockTypes.Table, BlockTypes.Form, BlockTypes.TableOfContents)
    for block in page.contained_blocks(document, kinds):
        box = _block_box(block, scale)
        shared = max(0.0, min(box[2], region.right) - max(box[0], region.left)) * max(
            0.0, min(box[3], region.bottom) - max(box[1], region.top)
        )
        block_area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
        region_area = max(1.0, region.width * region.height)
        # The table is mostly in the region, or the region is mostly table.
        if shared < 0.5 * block_area and shared < 0.5 * region_area:
            continue
        cells = block.contained_blocks(document, (BlockTypes.TableCell,))
        rows, columns = {cell.row_id for cell in cells}, {cell.col_id for cell in cells}
        if len(rows) >= 3 and len(columns) >= 2:
            return True
        if not cells and (getattr(block, "html", None) or "").lower().count("<tr") >= 3:
            return True
    return False


def is_unrestated_text(text: str, descriptions: Sequence[str]) -> bool:
    """A block inside a described figure holds words that only it has.

    Marker's reading of a chart is fragments: labels the description has too,
    numbers cut short, pieces of words. A real sentence that the description
    leaves out is something else. The block counts as such when at least
    ``UNRESTATED_WORDS`` of its words of three letters or more are not in the
    description of the figure it lies in. Numbers are left out of the count:
    Marker's cut-short numbers are the reason its reading is replaced.
    """
    said = {word for description in descriptions for word in _words(description)}
    own = [
        word for word in _words(text) if len(word) >= 3 and not word.isdigit() and word not in said
    ]
    return len(own) >= UNRESTATED_WORDS


def drop_figure_blocks(
    document: Any,
    page: Any,
    described: Sequence[FigureResult],
    scale: float,
    margin: tuple[float, float],
) -> int:
    """Take Marker's reading of the described figures out of the page.

    A block that lies inside a described region goes: it is the figure read as a
    table or as loose words. It stays when it holds text that the description
    does not restate (``is_unrestated_text``): a model that calls a boxed
    paragraph or a block of footnotes a figure must not cost the page its words.
    A short block just above or below a figure (within ``margin`` points) goes
    too when its words are nearly all in the description: an axis label, the
    title printed inside the figure. Captions, headings and footnotes stay
    wherever they are: on a scanned page the drawn region can reach down over
    the caption, and "Figure 4.5: ..." is what a reader looks a figure up by.
    Returns how many blocks were taken out.
    """
    from marker.schema import BlockTypes

    if not described or not page.structure:
        return 0
    protected = (
        BlockTypes.PageHeader,
        BlockTypes.PageFooter,
        BlockTypes.SectionHeader,
        BlockTypes.Caption,
        BlockTypes.Footnote,
    )
    kept, dropped = [], 0
    for block_id in page.structure:
        block = document.get_block(block_id)
        text = block.raw_text(document)
        if block.block_type in protected or _CAPTION.match(text):
            kept.append(block_id)
            continue
        box = _block_box(block, scale)
        inside = [r for r in described if r.region.share_inside(*box) >= INSIDE_FIGURE]
        if inside:
            if is_unrestated_text(text, [result.description for result in inside]):
                kept.append(block_id)
            else:
                dropped += 1
            continue
        words = _words(text)
        near = [
            result
            for result in described
            if box[3] >= result.region.top - margin[0]
            and box[1] <= result.region.bottom + margin[1]
        ]
        if near and words and len(words) <= 40:
            said = {word for result in near for word in _words(result.description)}
            if sum(1 for word in words if word in said) >= LABEL_OVERLAP * len(words):
                dropped += 1
                continue
        kept.append(block_id)
    page.structure = kept
    return dropped


class MarkerEngine:
    def __init__(
        self,
        mode: str = "fast",
        pdftext_workers: int | None = None,
        positional_margins: bool = False,
        figures: FigureReader | None = None,
        table_model: str | None = None,
        tables_when: str = "split",
        ollama_url: str = "http://127.0.0.1:11434",
        vlm_timeout: float = 300.0,
    ) -> None:
        if mode not in MODES:
            raise EngineUnavailable(f"marker mode must be one of {MODES}, got {mode!r}")
        if tables_when not in ("split", "always"):
            raise EngineUnavailable(f"--tables-when must be split or always, got {tables_when!r}")
        self.mode = mode
        self.figures = figures
        self.table_model = table_model
        self.tables_when = tables_when
        self.ollama_url = ollama_url
        self.vlm_timeout = vlm_timeout
        self.engine_id = f"marker-{mode}"
        if figures is not None:
            self.engine_id += f"+{figures.suffix}"
        if table_model:
            self.engine_id += f"+tab-{engine_slug(table_model)}"
        self.pdftext_workers = pdftext_workers
        self.positional_margins = positional_margins
        # Recorded in the manifest: these change what the same engine id writes.
        self.settings: dict[str, Any] = {
            "positional_margins": positional_margins,
            "plain_numbers": True,
        }
        if figures is not None:
            self.settings.update(figures.settings)
        if table_model:
            self.settings["tables.model"] = table_model
            self.settings["tables.when"] = tables_when
        self._models: dict[str, Any] | None = None
        self._table_model_digest = ""
        self.model_load_seconds = 0.0

    def preflight(self) -> None:
        self._ensure_models()
        if self.figures is not None:
            self.figures.preflight()
        if self.table_model:
            from pdf_convert.ollama import OllamaClient

            self._table_model_digest, _ = OllamaClient(self.ollama_url).check_model(
                self.table_model
            )

    def versions(self) -> dict[str, str]:
        versions = package_versions("marker-pdf", "surya-ocr", "indra-ocr", "pdftext", "torch")
        if self.figures is not None:
            versions.update(self.figures.versions())
        if self.table_model:
            versions["tables.model"] = self.table_model
            if self._table_model_digest:
                versions["tables.model_digest"] = self._table_model_digest
        return versions

    def _ensure_models(self) -> dict[str, Any]:
        if self._models is None:
            started = time.perf_counter()
            try:
                from marker.models import create_model_dict

                # Same switches as Marker's own CLI: `fast` needs neither the VLM
                # server nor torch weights beyond the ONNX models.
                models = create_model_dict(
                    load_indra=True,
                    no_server=self.mode == "fast",
                )
            except Exception as exc:  # noqa: BLE001 - any load failure is fatal for the run
                raise EngineUnavailable(
                    f"could not load Marker models for mode {self.mode!r}: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            if self.mode == "balanced":
                _start_vlm_server(models)
            self._models = models
            self.model_load_seconds = time.perf_counter() - started
        return self._models

    def marker_config(self, pages: Sequence[int]) -> dict[str, Any]:
        config: dict[str, Any] = {
            "mode": self.mode,
            "page_range": [page - 1 for page in pages],
            "paginate_output": True,
            "extract_images": False,
            "disable_links": True,  # no <span id=...> anchors in text meant for retrieval
            "disable_tqdm": True,
        }
        if not self.positional_margins:
            # Zones of zero height: nothing is a header or footer by position alone.
            config["header_zone"] = 0.0
            config["footer_zone"] = 0.0
        if self.pdftext_workers is not None:
            config["pdftext_workers"] = self.pdftext_workers
        return config

    def convert_pages(self, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
        from marker.converters.pdf import PdfConverter

        models = self._ensure_models()
        config = self.marker_config(pages)

        started = time.perf_counter()
        descriptions: dict[int, list[str]] = {}
        figure_counts: dict[int, dict[str, Any]] = {}
        table_counts: dict[int, dict[str, Any]] = {}
        if self.figures is None and not self.table_model:
            converter = PdfConverter(artifact_dict=models, config=config)
            rendered = converter(str(pdf_path))
        else:
            rendered = self._convert_with_model(
                PdfConverter, models, config, pdf_path, descriptions, figure_counts, table_counts
            )
        per_page = (time.perf_counter() - started) / max(len(pages), 1)

        by_page = split_paginated_markdown(rendered.markdown)
        # Marker reports how each page's text was obtained: "pdftext" is the PDF
        # text layer, anything else means the page went through OCR.
        methods: dict[int, str] = {}
        for stats in (rendered.metadata or {}).get("page_stats", []):
            method = str(stats.get("text_extraction_method") or "")
            if method and method != "pdftext":
                methods[int(stats["page_id"]) + 1] = f"ocr:{method}"
        outputs: dict[int, PageOutput] = {}
        for page in pages:
            markdown = plain_numbers(by_page.get(page, ""))
            # The descriptions go in after the number fix: they are not Marker's text.
            for block in descriptions.get(page, []):
                markdown = f"{markdown.rstrip()}\n\n{block}" if markdown.strip() else block
            outputs[page] = PageOutput(
                markdown=markdown,
                seconds=per_page,
                note=methods.get(page),
                figures=figure_counts.get(page),
                tables=table_counts.get(page),
            )
        return outputs

    def _convert_with_model(
        self,
        converter_class: Any,
        models: dict[str, Any],
        config: dict[str, Any],
        pdf_path: Path,
        descriptions: dict[int, list[str]],
        figure_counts: dict[int, dict[str, Any]],
        table_counts: dict[int, dict[str, Any]],
    ) -> Any:
        """Marker's conversion in its two halves, with the model's work in between.

        Marker first builds the document (layout, text, tables); here the table
        check runs as one of its steps. Then the figures are described and Marker's
        own reading of them is taken out, and only then is the page text written.
        """
        from pdf_convert.pdfio import PdfFile

        log = None
        extra: dict[str, Any] = {}
        if self.table_model:
            from pdf_convert.engines.marker_llm import SERVICE_PATH, RequestLog, service_config

            log = RequestLog()
            config.update(
                service_config(
                    self.table_model, self.ollama_url, self.vlm_timeout, log, self.tables_when
                )
            )
            extra["llm_service"] = SERVICE_PATH
        converter = converter_class(artifact_dict=models, config=config, **extra)
        document = converter.build_document(str(pdf_path))
        if log is not None:
            if log.unreachable:
                raise EngineUnavailable(f"the table check lost its model: {log.unreachable}")
            table_counts.update(log.by_page())

        if self.figures is not None:
            regions = self.figures.regions
            with PdfFile(pdf_path) as pdf:
                for page in document.pages:
                    number = page.page_id + 1
                    width, height = pdf.page_size(number)
                    scale = width / max(1.0, float(page.polygon.width))

                    def is_table(region: Region, page: Any = page, scale: float = scale) -> bool:
                        return has_table_block(document, page, region, scale)

                    found = self.figures.read(pdf, number, is_table=is_table)
                    counts = found.counts()
                    if counts is None:
                        continue
                    counts["marker_blocks_replaced"] = drop_figure_blocks(
                        document,
                        page,
                        found.described,
                        scale,
                        (regions.band_above * height, regions.band_below * height),
                    )
                    figure_counts[number] = counts
                    if found.blocks:
                        descriptions[number] = found.blocks

        renderer = converter.resolve_dependencies(converter.renderer)
        return renderer(document)

    def close(self) -> None:
        if self._models is not None:
            try:
                from marker.models import shutdown_models

                shutdown_models(self._models)
            finally:
                self._models = None
