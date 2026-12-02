"""Have a vision model describe the charts and diagrams of a page.

``figure_regions`` finds what is drawn on a page. For each such region this
module shows a vision model the strip of the page that holds it, with the title
above and the caption below, and asks for the figure's content as text: every
label with its value for a chart, every arrow for a diagram. A region that is
not a figure (a ruled table, a boxed note) comes back as ``[NO FIGURE]`` and
adds nothing.

Nothing is dropped silently. Every region ends as ``described``, ``none`` (the
model saw no figure), ``table`` (not asked: a table grid that the converter
already returned as a table) or ``failed`` (with the reason), and the counts go
into the page's record in the manifest. An unreachable server stops the run.

A description is a machine reading. It is put into the page under the label of
``pdf_convert.figures``, and where the PDF itself holds the text of the figure
(a chart drawn as vector graphics), every number the model states is checked
against it; numbers the PDF does not have are listed in the manifest.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pdf_convert.cache import engine_slug
from pdf_convert.engines.base import EngineError, EngineUnavailable
from pdf_convert.figure_regions import Region, RegionConfig, band, find_regions
from pdf_convert.figures import label_description, unsupported_numbers
from pdf_convert.ollama import DEFAULT_ENDPOINT, OllamaClient
from pdf_convert.pdfio import PdfFile

NO_FIGURE = "[NO FIGURE]"
# Change this when the prompt changes, or the way an answer is read: it is part of
# the cache entry's settings, so pages described under another version are not
# mixed with new ones.
#   2: "[NO FIGURE]" anywhere in an answer, or a Kind line that names several kinds,
#      means no figure; a block of text the description does not restate stays.
PROMPT_VERSION = 2
PROMPT = (
    "This image is a strip of a document page. It may show a chart, a diagram or another "
    "figure, with some of the page's ordinary text above or below it.\n\n"
    "If it shows a figure, write down what the figure says, as plain text lines. Start with\n"
    "Kind: bar chart, line chart, pie chart, flowchart, organisation chart, diagram, map, "
    "photo, stamp or other\n"
    "Title: the figure's title or caption as printed, if it has one\n"
    "and go on, depending on the kind:\n"
    "- A chart: one line per data point, the label, a colon and the value, for example "
    "`March: 4,210`. Every label and every number exactly as printed. If the chart has "
    "several series, put the series name first, for example `2024, March: 4,210`.\n"
    "- A flowchart or process diagram: one line per arrow, the text of the box the arrow "
    "leaves, `->`, and the text of the box it points to. If the arrow carries a label such "
    "as Yes or No, put it in brackets after the box it leaves, for example "
    "`Amount above 500? (Yes) -> Manager approval`. Write a label only on the line of its "
    "own arrow. Include every arrow, also one that leads back into the main path.\n"
    "- An organisation chart: one line for every box, the role, a colon, the name of the "
    "person in that box and the box it reports to, for example "
    "`Head of Sales: J. Smith, reports to Managing Director`. The box at the top reports "
    "to nobody.\n"
    "- Anything else: each label, and what it is connected to as `label -> label`.\n\n"
    "Copy text and numbers exactly as printed. Where you cannot read a label or a number, "
    "write `unreadable` in its place. Do not guess, and do not work out values that are not "
    "printed. Do not copy the page's ordinary text. Do not add comments.\n\n"
    "A table is not a figure, even when it has lines around it. If the image shows no "
    "figure, only a table, a form, a list, plain text, a logo, a ruled line or decoration, "
    f"answer with exactly: {NO_FIGURE}"
)
# What a model calls a region it describes although it is not a figure. Such an
# answer is treated as "no figure": the converter's own reading of a table stays.
NOT_A_FIGURE = (
    "table",
    "form",
    "text",
    "paragraph",
    "list",
    "logo",
    "header",
    "footer",
    "page",
    "none",
)
_KIND = re.compile(r"(?im)^\s*kind\s*:\s*(.+?)\s*$")
_KIND_LINE_DONE = re.compile(r"(?im)^\s*kind\s*:[ \t]*([^\n]+?)[ \t]*\n")  # the line has ended
TEXT_HINT = (
    "\n\nThe PDF holds this text in and around the figure, in no particular order. Use it to "
    "copy labels and numbers exactly:\n{text}"
)
MAX_DESCRIPTION_CHARS = 6000

OUTCOME_DESCRIBED = "described"
OUTCOME_NONE = "none"
OUTCOME_TABLE = "table"
OUTCOME_FAILED = "failed"

_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n(.*)\n```\s*$", re.S)


def has_table(markdown: str) -> bool:
    """True when the page text holds a table of at least three rows and two columns."""
    text = markdown or ""
    if text.lower().count("<tr") >= 3 and "<table" in text.lower():
        return True
    rows = [
        line
        for line in text.splitlines()
        if line.strip().startswith("|") and not _SEPARATOR_ROW.match(line)
    ]
    return sum(1 for row in rows if row.strip().strip("|").count("|") >= 1) >= 3


def clean_answer(answer: str) -> str:
    """The model's answer without a code fence around it and without blank lines."""
    text = answer.strip()
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    lines = [line.rstrip() for line in text.replace("\r", "\n").split("\n")]
    return "\n".join(line for line in lines if line.strip())


def says_no_figure(text: str) -> bool:
    """The answer holds the ``[NO FIGURE]`` sentinel, or is it without its brackets.

    Anywhere, not only as the whole answer: a model also writes "Kind: [NO FIGURE]".
    An answer that says both "no figure" and something else is not a description to
    put into a page.
    """
    bare = text.strip().strip("`'\"*. \n").upper()
    return NO_FIGURE in text.upper() or bare == NO_FIGURE.strip("[]")


def declared_kind(text: str) -> str | None:
    """What the model says the region is, from its ``Kind:`` line, in lower case."""
    found = _KIND.search(text)
    return found.group(1).strip(" .`*").lower() if found else None


def is_not_a_figure(kind: str | None) -> bool:
    """The ``Kind:`` line does not name a figure.

    It names a table, a form or text, which the model described although it should
    not; or it is the prompt's own list of kinds ("bar chart, line chart, ... or
    other"), copied out by a model that found nothing to describe.
    """
    if not kind:
        return False
    if kind.count(",") >= 2 or kind.endswith("or other"):
        return True
    return any(kind == name or kind.startswith(name + " ") for name in NOT_A_FIGURE)


def settles_no_figure(text: str) -> bool:
    """An answer that is still being written already says the region is not a figure.

    True once the sentinel is there, or once the ``Kind:`` line is complete and
    names something that is not a figure. Nothing after that can change the outcome.
    """
    if says_no_figure(text):
        return True
    found = _KIND_LINE_DONE.search(text)
    return bool(found) and is_not_a_figure(found.group(1).strip(" .`*").lower())


@dataclass
class FigureResult:
    region: Region
    outcome: str
    seconds: float = 0.0
    description: str = ""
    error: str | None = None
    # Numbers the description states that the PDF's own text around the figure does
    # not hold. None when the PDF has no text there to compare with (a picture, a scan).
    unconfirmed: list[str] | None = None
    kind: str | None = None  # what the model called the region: "bar chart", "table", ...


@dataclass
class PageFigures:
    """What the figure pass did on one page."""

    model: str
    results: list[FigureResult] = field(default_factory=list)

    @property
    def blocks(self) -> list[str]:
        """The labelled descriptions, top to bottom, ready to be added to the page text."""
        return [
            label_description(self.model, result.description)
            for result in self.results
            if result.outcome == OUTCOME_DESCRIBED
        ]

    @property
    def described(self) -> list[FigureResult]:
        return [result for result in self.results if result.outcome == OUTCOME_DESCRIBED]

    @property
    def seconds(self) -> float:
        return sum(result.seconds for result in self.results)

    def counts(self) -> dict[str, Any] | None:
        """For the manifest; ``None`` when nothing on the page is drawn."""
        if not self.results:
            return None
        tally = {
            "regions": len(self.results),
            **{
                outcome: sum(1 for result in self.results if result.outcome == outcome)
                for outcome in (OUTCOME_DESCRIBED, OUTCOME_NONE, OUTCOME_TABLE, OUTCOME_FAILED)
            },
            "seconds": round(self.seconds, 2),
        }
        kinds = [result.kind or "not named" for result in self.described]
        if kinds:
            tally["kinds"] = {kind: kinds.count(kind) for kind in dict.fromkeys(kinds)}
        errors = [result.error for result in self.results if result.error]
        if errors:
            tally["errors"] = [error[:300] for error in errors]
        checked = [result for result in self.described if result.unconfirmed is not None]
        if checked:
            tally["numbers_checked_against_pdf_text"] = len(checked)
            unconfirmed = [number for result in checked for number in result.unconfirmed]
            if unconfirmed:
                tally["numbers_not_in_pdf_text"] = unconfirmed[:50]
        return tally


class FigureReader:
    """Describes the figures of a page with a vision model served by Ollama."""

    def __init__(
        self,
        model: str,
        endpoint: str = DEFAULT_ENDPOINT,
        *,
        dpi: int = 170,
        max_side: int = 1700,
        timeout: float = 300.0,
        num_ctx: int = 8192,
        num_predict: int = 1536,
        keep_alive: str = "30m",
        regions: RegionConfig | None = None,
    ) -> None:
        self.model = model
        self.client = OllamaClient(endpoint)
        self.suffix = f"fig-{engine_slug(model)}"
        self.dpi = dpi
        self.max_side = max_side
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.keep_alive = keep_alive
        self.regions = regions or RegionConfig()
        # Recorded in the manifest: these change what the same engine id writes.
        self.settings = {
            "figures.model": model,
            "figures.dpi": dpi,
            "figures.prompt": PROMPT_VERSION,
            "figures.regions": self.regions.to_json(),
        }
        self._server_version = ""
        self._model_digest = ""

    def preflight(self) -> None:
        self._model_digest, self._server_version = self.client.check_model(self.model)

    def versions(self) -> dict[str, str]:
        versions = {"figures.model": self.model}
        if self._server_version:
            versions["figures.ollama"] = self._server_version
        if self._model_digest:
            versions["figures.model_digest"] = self._model_digest
        return versions

    def read(
        self,
        pdf: PdfFile,
        page: int,
        *,
        is_table: Callable[[Region], bool] | None = None,
    ) -> PageFigures:
        """Describe what is drawn on ``page``.

        ``is_table(region)`` says whether the converter already has that region as a
        table; a region that also looks like a table grid is then not shown to the
        model. Raises ``EngineUnavailable`` when the server is gone; any other failure
        is recorded for the region it happened on.
        """
        found = PageFigures(self.model)
        width, height = pdf.page_size(page)
        gray = pdf.render_gray(page, dpi=self.regions.dpi)
        for region in find_regions(gray, width, height, self.regions):
            if region.ruled_table and is_table is not None and is_table(region):
                found.results.append(FigureResult(region, OUTCOME_TABLE))
                continue
            found.results.append(self._describe(pdf, page, region, width, height))
        return found

    def _describe(
        self, pdf: PdfFile, page: int, region: Region, width: float, height: float
    ) -> FigureResult:
        started = time.perf_counter()
        top, bottom = band(region, height, self.regions)
        try:
            png = pdf.render_band_png(page, top, bottom, dpi=self.dpi, max_side=self.max_side)
            # A figure drawn as vector graphics has its labels in the PDF's text: in
            # the drawing and just outside it (axis labels, a legend, the title).
            drawn = (
                pdf.picture_share(page, region.left, region.top, region.right, region.bottom) < 0.5
            )
            around = pdf.text_in_box(
                page,
                0.0,
                max(top, region.top - 0.045 * height),
                width,
                min(bottom, region.bottom + 0.035 * height),
            )
        except Exception as exc:  # noqa: BLE001 - a region that cannot be rendered has failed
            return FigureResult(
                region,
                OUTCOME_FAILED,
                time.perf_counter() - started,
                error=f"render failed: {type(exc).__name__}: {exc}",
            )
        around = " ".join(around.split())
        has_text = drawn and len(around.split()) >= 3
        prompt = PROMPT + (TEXT_HINT.format(text=around[:2500]) if has_text else "")
        try:
            answer = self.client.ask_about_image(
                self.model,
                prompt,
                png,
                timeout=self.timeout,
                num_ctx=self.num_ctx,
                num_predict=self.num_predict,
                keep_alive=self.keep_alive,
                # A model that starts to copy out a table goes on for a minute.
                stop_when=settles_no_figure,
            )
        except EngineUnavailable:
            raise
        except EngineError as exc:
            return FigureResult(
                region, OUTCOME_FAILED, time.perf_counter() - started, error=str(exc)
            )
        seconds = time.perf_counter() - started
        text = clean_answer(answer)
        kind = declared_kind(text)
        if says_no_figure(text) or is_not_a_figure(kind):
            return FigureResult(region, OUTCOME_NONE, seconds, kind=kind)
        if len(text) < 10:
            return FigureResult(
                region,
                OUTCOME_FAILED,
                seconds,
                error=f"answer too short to be a description: {text!r}",
            )
        if len(text) > MAX_DESCRIPTION_CHARS:
            return FigureResult(
                region,
                OUTCOME_FAILED,
                seconds,
                error=f"description of {len(text)} characters, more than {MAX_DESCRIPTION_CHARS}",
            )
        unconfirmed = None
        if has_text:
            # Against everything the PDF holds in the strip the model was shown.
            unconfirmed = unsupported_numbers(text, pdf.text_in_box(page, 0.0, top, width, bottom))
        return FigureResult(
            region, OUTCOME_DESCRIBED, seconds, text, unconfirmed=unconfirmed, kind=kind
        )
