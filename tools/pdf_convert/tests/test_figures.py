"""Figures: finding what is drawn, asking a vision model, and what ends up in the cache.

No test here talks to a real model: the vision model is ``fakes.FakeOllama``, and
Marker is replaced by a stand-in that builds a document from blocks given to it.
"""

from __future__ import annotations

import json
import random
import sys
import time
import types
from pathlib import Path

import pymupdf
import pytest

from benchlib import corpus, score
from fakes import TEXT, FakeEngine, FakeOllama, make_pdf
from pdf_convert import cli
from pdf_convert.cache import STATUS_OK, Manifest, PageRecord
from pdf_convert.convert import ConvertOptions, convert_pdf
from pdf_convert.engines import EngineUnavailable, build_engine
from pdf_convert.figure_pass import (
    NO_FIGURE,
    FigureReader,
    clean_answer,
    declared_kind,
    has_table,
    is_not_a_figure,
    says_no_figure,
    settles_no_figure,
)
from pdf_convert.figure_regions import Region, RegionConfig, find_regions
from pdf_convert.figures import (
    description_blocks,
    label_description,
    numbers_in,
    unsupported_numbers,
)
from pdf_convert.pdfio import PdfFile

MODEL = "qwen2.5vl:3b"  # the model the fake server has
CHART_ANSWER = "Kind: bar chart\nTitle: Chargebacks by site\nBokafu: 420\nMesola: 388"


@pytest.fixture(scope="module")
def pages(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """A five-page PDF: prose, a bar chart, a ruled table, a flowchart as a picture, a scan
    of a chart; with what the generator knows about each page."""
    rng = random.Random(5)
    names = corpus.Names(rng)
    fonts = corpus.Fonts()
    nouns = corpus.TOPICS[0][1]
    document = pymupdf.open()
    contents = {}

    def new_page() -> pymupdf.Page:
        return document.new_page(width=corpus.PAGE_WIDTH, height=corpus.PAGE_HEIGHT)

    contents[1] = corpus.draw_prose(new_page(), fonts, rng, names, nouns, [("1. Scope", 17.0)])
    contents[2] = corpus.draw_figure_page(
        new_page(), fonts, rng, names, nouns, [], kind="bar", rendering="vector",
        figure_id="p2-f1", figure_number="1.1",
    )  # fmt: skip
    contents[3] = corpus.draw_table(new_page(), fonts, rng, names, nouns, [], "1.1")
    contents[4] = corpus.draw_figure_page(
        new_page(), fonts, rng, names, nouns, [], kind="flowchart", rendering="image",
        figure_id="p4-f1", figure_number="1.2",
    )  # fmt: skip
    scratch = pymupdf.open()
    scan = scratch.new_page(width=corpus.PAGE_WIDTH, height=corpus.PAGE_HEIGHT)
    contents[5] = corpus.draw_figure_page(
        scan, fonts, rng, names, nouns, [], kind="pie", rendering="scan",
        figure_id="p5-f1", figure_number="1.3",
    )  # fmt: skip
    jpeg = corpus.degrade(scan, rng)
    scratch.close()
    new_page().insert_image(pymupdf.Rect(0, 0, corpus.PAGE_WIDTH, corpus.PAGE_HEIGHT), stream=jpeg)
    path = tmp_path_factory.mktemp("figures") / "pages.pdf"
    document.save(path)
    document.close()
    return {"pdf": path, "contents": contents}


def regions_of(pdf_path: Path, page: int) -> list[Region]:
    config = RegionConfig()
    with PdfFile(pdf_path) as pdf:
        width, height = pdf.page_size(page)
        return find_regions(pdf.render_gray(page, dpi=config.dpi), width, height, config)


# ---- what is drawn -----------------------------------------------------------------


def test_a_page_of_text_has_no_drawn_region(pages) -> None:
    assert regions_of(pages["pdf"], 1) == []


@pytest.mark.parametrize("page", [2, 4, 5], ids=["vector chart", "picture", "scanned chart"])
def test_a_figure_is_one_region_whatever_it_is_made_of(pages, page: int) -> None:
    found = regions_of(pages["pdf"], page)

    assert len(found) == 1
    region = found[0]
    assert not region.ruled_table
    assert region.width > 0.3 * corpus.PAGE_WIDTH
    assert region.height > 0.15 * corpus.PAGE_HEIGHT
    # It is where the page has no body text: below the first paragraph, above the caption.
    assert corpus.TOP < region.top < region.bottom < corpus.BOTTOM


def test_a_ruled_table_is_a_region_marked_as_a_table_grid(pages) -> None:
    found = regions_of(pages["pdf"], 3)

    assert len(found) == 1
    assert found[0].ruled_table


def test_a_single_rule_or_a_heading_bar_is_not_a_region(tmp_path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "A heading over a rule")
    page.draw_line((72, 110), (520, 110), color=(0, 0, 0), width=1)
    page.draw_rect(pymupdf.Rect(72, 300, 520, 316), color=(0, 0, 0), fill=(0, 0, 0))  # a title bar
    for row in range(20):
        page.insert_text((72, 350 + row * 16), "Ordinary text, line after line, " * 2)
    path = tmp_path / "rule.pdf"
    document.save(path)
    document.close()

    assert regions_of(path, 1) == []


def test_share_inside_tells_how_much_of_a_box_a_region_holds() -> None:
    region = Region(100, 100, 300, 300)
    assert region.share_inside(150, 150, 250, 250) == 1.0
    assert region.share_inside(200, 200, 400, 400) == pytest.approx(0.25)
    assert region.share_inside(400, 400, 500, 500) == 0.0


# ---- reading the model's answer ----------------------------------------------------


KIND_LIST = (
    "bar chart, line chart, pie chart, flowchart, organisation chart, diagram, map, photo, "
    "stamp or other"
)


def test_answers_that_mean_no_figure() -> None:
    assert says_no_figure(NO_FIGURE)
    assert says_no_figure(" `[NO FIGURE]`. ")
    assert says_no_figure("no figure")
    assert says_no_figure("Kind: [NO FIGURE]")  # the sentinel where a kind was asked for
    assert says_no_figure("Kind: diagram\nA -> B\n[no figure]")  # both: not a description
    assert not says_no_figure("Kind: bar chart")
    assert not says_no_figure("Kind: diagram\nNo figure number is printed -> Start")
    assert declared_kind("Kind: Table\nTitle: Table 3-2") == "table"
    assert declared_kind("**no kind line**") is None
    assert is_not_a_figure("table") and is_not_a_figure("form") and is_not_a_figure("text block")
    assert is_not_a_figure(KIND_LIST)  # the prompt's own list, copied out
    assert not is_not_a_figure("bar chart") and not is_not_a_figure("stamp")
    assert not is_not_a_figure("flowchart or process diagram")
    assert not is_not_a_figure(None)


def test_an_answer_is_settled_as_soon_as_it_names_no_figure() -> None:
    assert settles_no_figure("Kind: table\n")
    assert settles_no_figure("```\nKind: Table\nTitle: Table 3-2\n| a | b |")
    assert settles_no_figure(f"Kind: {KIND_LIST}\nTitle:")
    assert settles_no_figure("Kind: [NO FIGURE]")
    assert settles_no_figure("[NO FIGURE]")
    # Not yet: the kind may still become "table of contents diagram", or a figure follows.
    assert not settles_no_figure("Kind: tab")
    assert not settles_no_figure("Kind: table")
    assert not settles_no_figure("[NO FIG")
    assert not settles_no_figure("Kind: bar chart\nTitle: Chargebacks\nBokafu: 420\n")


def test_clean_answer_drops_the_fence_and_blank_lines() -> None:
    assert clean_answer("```text\nKind: pie chart\n\nA: 1\n```") == "Kind: pie chart\nA: 1"
    assert clean_answer("Kind: pie chart\r\n\r\nA: 1 ") == "Kind: pie chart\nA: 1"


def test_has_table_wants_three_rows_of_two_columns() -> None:
    table = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    assert has_table(table)
    assert not has_table("| a | b |\n|---|---|\n| 1 | 2 |")
    assert not has_table("| only |\n|---|\n| one |\n| column |\n| here |")
    assert has_table("<table><tr><td>a</td></tr><tr><td>b</td></tr><tr><td>c</td></tr></table>")
    assert not has_table("No table, just a | in a sentence.")


def test_labels_and_number_checks() -> None:
    block = label_description("m:7b", "Kind: bar chart\n\nBokafu: 4,210\n")
    assert block == "Figure (described from the image by m:7b): Kind: bar chart\nBokafu: 4,210"
    page = f"Text before.\n\n{block}\n\nText after 99."
    assert description_blocks(page) == ["Kind: bar chart\nBokafu: 4,210"]
    assert numbers_in("1. first item\n- 4,210 and 12.50 in 2024.") == ["4210", "12.5", "2024"]
    assert unsupported_numbers("Bokafu: 4,270\nMesola: 388", "Bokafu 4,210 Mesola 388") == ["4270"]


# ---- asking the model --------------------------------------------------------------


def reader_for(ollama: FakeOllama, **options) -> FigureReader:
    return FigureReader(MODEL, ollama.url, dpi=60, **options)


def test_a_figure_is_described_and_its_numbers_checked_against_the_pdf(pages, ollama) -> None:
    figure = pages["contents"][2].figures[0]
    wrong = "Kind: bar chart\n" + "\n".join(
        f"{fact['label']}: {fact['value']}" for fact in figure["facts"]
    )
    ollama.replies = [(200, {"message": {"content": wrong + "\nMade up: 98,765"}})]

    with PdfFile(pages["pdf"]) as pdf:
        found = reader_for(ollama).read(pdf, 2)

    assert [result.outcome for result in found.results] == ["described"]
    assert found.results[0].kind == "bar chart"
    assert found.blocks[0].startswith(f"Figure (described from the image by {MODEL}): Kind:")
    # The chart is vector graphics: the PDF has its labels, so the made-up number shows.
    assert found.results[0].unconfirmed == ["98765"]
    counts = found.counts()
    assert counts["regions"] == 1 and counts["described"] == 1 and counts["failed"] == 0
    assert counts["kinds"] == {"bar chart": 1}
    assert counts["numbers_not_in_pdf_text"] == ["98765"]
    request = ollama.requests[0]
    assert request["model"] == MODEL and len(request["messages"][0]["images"]) == 1
    prompt = request["messages"][0]["content"]
    assert figure["facts"][0]["label"] in prompt  # the PDF's own text of the figure is passed on
    assert NO_FIGURE in prompt


def test_a_picture_has_no_pdf_text_to_check_against(pages, ollama) -> None:
    ollama.replies = [(200, {"message": {"content": "Kind: flowchart\nA -> B (Yes)"}})]

    with PdfFile(pages["pdf"]) as pdf:
        found = reader_for(ollama).read(pdf, 4)

    assert found.results[0].outcome == "described"
    assert found.results[0].unconfirmed is None
    assert "numbers_checked_against_pdf_text" not in found.counts()
    assert "The PDF holds this text" not in ollama.requests[0]["messages"][0]["content"]


@pytest.mark.parametrize(
    "answer",
    [
        NO_FIGURE,
        "Kind: table\nTitle: Table 1.1\nReference: TR-1",
        "Kind: [NO FIGURE]",
        f"Kind: {KIND_LIST}\nTitle: the figure's title or caption as printed, if it has one",
        f"Kind: {KIND_LIST}\nTitle: Guidelines\n1 Introduction\nThe concern regarding disposal",
    ],
    ids=["sentinel", "table", "sentinel as the kind", "the prompt copied out", "page text"],
)
def test_a_region_the_model_does_not_call_a_figure_adds_nothing(pages, ollama, answer) -> None:
    ollama.replies = [(200, {"message": {"content": answer}})]

    with PdfFile(pages["pdf"]) as pdf:
        found = reader_for(ollama).read(pdf, 3)  # no is_table: the model is asked

    assert [result.outcome for result in found.results] == ["none"]
    assert found.blocks == []
    assert found.counts()["none"] == 1


def test_an_answer_that_copies_out_a_table_is_cut_off_at_its_first_line(pages, ollama) -> None:
    """A model that starts with "Kind: table" goes on to copy the table: a minute of writing
    that nobody reads."""
    rows = "".join(f"\nReference TR-{row}: {row * 17} units settled" for row in range(400))
    ollama.replies = [(200, {"message": {"content": "Kind: table" + rows}})]
    ollama.piece_delay = 0.002

    with PdfFile(pages["pdf"]) as pdf:
        found = reader_for(ollama).read(pdf, 3)
    deadline = time.monotonic() + 5.0
    while not ollama.cut_off and time.monotonic() < deadline:
        time.sleep(0.01)  # the server notices at its next write

    assert [result.outcome for result in found.results] == ["none"]
    assert found.results[0].kind == "table"
    assert ollama.requests[0]["stream"] is True
    assert ollama.cut_off == 1
    assert ollama.pieces_sent < 200  # of some 2,400


def test_a_table_grid_the_converter_has_as_a_table_is_not_shown_to_the_model(pages, ollama) -> None:
    with PdfFile(pages["pdf"]) as pdf:
        found = reader_for(ollama).read(pdf, 3, is_table=lambda region: True)
        chart = reader_for(ollama).read(pdf, 2, is_table=lambda region: True)

    assert [result.outcome for result in found.results] == ["table"]
    # Calling it a table is not enough: a chart does not look like a grid, so it is asked about.
    assert [result.outcome for result in chart.results] == ["described"]
    assert len(ollama.requests) == 1


def test_a_failed_request_is_recorded_with_its_reason(pages, ollama) -> None:
    ollama.replies = [
        (500, {"error": "model runner has unexpectedly stopped"}),
        (200, {"message": {"content": "Mobile: 1 " * 300}, "done_reason": "length"}),
        (200, {"message": {"content": "ok"}}),
    ]
    reader = reader_for(ollama)

    with PdfFile(pages["pdf"]) as pdf:
        results = [reader.read(pdf, 2).results[0] for _ in range(3)]

    assert [result.outcome for result in results] == ["failed"] * 3
    assert "HTTP 500" in results[0].error
    assert "token limit" in results[1].error
    assert "too short" in results[2].error


def test_an_unreachable_server_stops_the_figure_pass(pages) -> None:
    reader = FigureReader(MODEL, "http://127.0.0.1:9", dpi=60)  # nothing listens here
    with pytest.raises(EngineUnavailable, match="cannot reach Ollama"):
        reader.preflight()
    with PdfFile(pages["pdf"]) as pdf, pytest.raises(EngineUnavailable):
        reader.read(pdf, 2)


def test_preflight_names_a_model_that_is_not_pulled(ollama) -> None:
    with pytest.raises(EngineUnavailable, match="is not pulled"):
        FigureReader("granite:none", ollama.url).preflight()


# ---- the Marker engine with figures ------------------------------------------------


class _Box:
    def __init__(self, bbox: tuple[float, float, float, float]) -> None:
        self.bbox = bbox
        self.width = bbox[2] - bbox[0]


class _Block:
    def __init__(self, block_id: int, kind: str, bbox, text: str) -> None:
        self.id = block_id
        self.block_type = kind
        self.polygon = _Box(bbox)
        self.text = text
        self.html = None

    def raw_text(self, document) -> str:
        return self.text

    def contained_blocks(self, document, kinds) -> list:
        return []


class _Page:
    def __init__(self, page_id: int, blocks: list[_Block]) -> None:
        self.page_id = page_id
        self.polygon = _Box((0, 0, corpus.PAGE_WIDTH, corpus.PAGE_HEIGHT))
        self.blocks = {block.id: block for block in blocks}
        self.structure = [block.id for block in blocks]

    def contained_blocks(self, document, kinds) -> list[_Block]:
        return [block for block in self.blocks.values() if block.block_type in kinds]


class _Document:
    def __init__(self, pages: list[_Page]) -> None:
        self.pages = pages

    def get_block(self, block_id: int) -> _Block:
        return next(page.blocks[block_id] for page in self.pages if block_id in page.blocks)


def install_fake_marker(monkeypatch, blocks_by_page: dict[int, list[_Block]]) -> None:
    """Marker's models, block types and converter, without Marker."""
    package = types.ModuleType("marker")
    package.__path__ = []
    models = types.ModuleType("marker.models")
    models.create_model_dict = lambda **_: {}
    models.shutdown_models = lambda _models: None
    schema = types.ModuleType("marker.schema")
    names = (
        "Table Form TableOfContents TableCell PageHeader PageFooter SectionHeader Text Caption "
        "Footnote"
    )
    schema.BlockTypes = types.SimpleNamespace(**{name: name for name in names.split()})
    converters = types.ModuleType("marker.converters")
    converters.__path__ = []
    pdf_module = types.ModuleType("marker.converters.pdf")

    class Converter:
        renderer = "markdown"

        def __init__(self, artifact_dict: dict, config: dict, **extra) -> None:
            self.config = config

        def build_document(self, path: str) -> _Document:
            return _Document(
                [_Page(index, blocks_by_page[index + 1]) for index in self.config["page_range"]]
            )

        def resolve_dependencies(self, renderer):
            def render(document: _Document) -> types.SimpleNamespace:
                dashes = "-" * 48
                parts = []
                for page in document.pages:
                    body = "\n\n".join(page.blocks[block_id].text for block_id in page.structure)
                    parts.append(f"\n\n{{{page.page_id}}}{dashes}\n\n{body}")
                return types.SimpleNamespace(markdown="".join(parts), metadata={})

            return render

    pdf_module.PdfConverter = Converter
    for name, module in (
        ("marker", package),
        ("marker.models", models),
        ("marker.schema", schema),
        ("marker.converters", converters),
        ("marker.converters.pdf", pdf_module),
    ):
        monkeypatch.setitem(sys.modules, name, module)


def test_marker_pages_get_the_description_instead_of_markers_reading_of_the_figure(
    pages, ollama, monkeypatch
) -> None:
    region = regions_of(pages["pdf"], 2)[0]
    blocks = [
        _Block(1, "PageHeader", (60, 30, 300, 45), "Operations Policy Manual"),
        _Block(2, "Text", (60, 95, 530, region.top - 20), "The paragraph above the chart."),
        # What Marker makes of a chart: a table of cut-off numbers, and loose labels.
        _Block(
            3,
            "Table",
            (region.left + 5, region.top + 5, region.right - 5, region.bottom - 5),
            "| 1,000 |\n|---|\n| 65 |\n| 00 |",
        ),  # fmt: skip
        _Block(
            4,
            "Text",
            (region.left, region.bottom + 2, region.right, region.bottom + 12),
            "Bokafu Mesola",
        ),  # fmt: skip
        _Block(
            5,
            "Caption",
            (60, region.bottom + 16, 530, region.bottom + 30),
            "Figure 1.1: Chargebacks by site",
        ),  # fmt: skip
        _Block(
            6, "Text", (60, region.bottom + 40, 530, 760), "The paragraph below mentions Bokafu."
        ),
        # Inside the figure too: pieces of words, and a note the model did not copy.
        _Block(
            7,
            "Text",
            (region.left + 10, region.top + 10, region.left + 120, region.top + 22),
            "Chargeb budg rchase 68",
        ),  # fmt: skip
        _Block(
            8,
            "Text",
            (region.left + 10, region.bottom - 24, region.right - 10, region.bottom - 8),
            "Source: settlement ledger, provisional until the audit closes.",
        ),  # fmt: skip
        # On a scanned page the drawn region can reach over the caption.
        _Block(
            10,
            "Text",
            (region.left + 10, region.bottom - 40, region.right - 10, region.bottom - 28),
            "Figure 1.2. Chargebacks by site",
        ),  # fmt: skip
        _Block(
            11,
            "Caption",
            (region.left + 10, region.bottom - 56, region.right - 10, region.bottom - 44),
            "Chargebacks by site (continued)",
        ),  # fmt: skip
    ]
    install_fake_marker(
        monkeypatch, {1: [_Block(9, "Text", (60, 95, 530, 700), "Only text.")], 2: blocks}
    )
    ollama.replies = [(200, {"message": {"content": CHART_ANSWER}})]
    engine = build_engine("marker", figures=f"ollama:{MODEL}", ollama_url=ollama.url, figure_dpi=60)

    assert engine.engine_id == "marker-fast+fig-qwen2.5vl-3b"
    assert engine.settings["figures.model"] == MODEL
    engine.preflight()
    assert engine.versions()["figures.model_digest"] == "abcdef012345"
    outputs = engine.convert_pages(pages["pdf"], [1, 2])

    assert outputs[1].markdown == "Only text." and outputs[1].figures is None
    text = outputs[2].markdown
    assert "| 65 |" not in text  # Marker's cut-off numbers are gone
    assert "rchase" not in text  # and its pieces of words
    assert "Bokafu Mesola" not in text  # and the axis label it read as a paragraph
    assert "The paragraph above the chart." in text
    assert "Figure 1.1: Chargebacks by site" in text  # the caption stays
    assert "The paragraph below mentions Bokafu." in text  # and so does ordinary text
    assert "provisional until the audit closes" in text  # and text only Marker has
    assert "Figure 1.2. Chargebacks by site" in text  # a caption inside the region, by its words
    assert "Chargebacks by site (continued)" in text  # and one Marker itself calls a caption
    assert text.endswith(f"Figure (described from the image by {MODEL}): {CHART_ANSWER}")
    assert outputs[2].figures["described"] == 1
    assert outputs[2].figures["marker_blocks_replaced"] == 3
    assert len(ollama.requests) == 1  # the page of text was not shown to the model


def test_a_model_that_calls_text_a_figure_does_not_cost_the_page_its_words(
    pages, ollama, monkeypatch
) -> None:
    """On a scanned page a model once described a block of footnotes as a diagram."""
    region = regions_of(pages["pdf"], 3)[0]
    box = (region.left + 4, region.top + 4, region.right - 4, region.bottom - 4)
    note = "3 http://www.whitehouse.gov/omb/circulars/a130/a130trans4.html"
    install_fake_marker(monkeypatch, {3: [_Block(3, "Text", box, note)]})
    ollama.replies = [(200, {"message": {"content": "Kind: diagram\nTitle: Footnotes"}})]
    engine = build_engine("marker", figures=f"ollama:{MODEL}", ollama_url=ollama.url, figure_dpi=60)

    outputs = engine.convert_pages(pages["pdf"], [3])

    assert outputs[3].markdown.startswith(note)
    assert outputs[3].figures["described"] == 1
    assert outputs[3].figures["marker_blocks_replaced"] == 0


def test_marker_keeps_its_own_text_when_the_model_sees_no_figure(
    pages, ollama, monkeypatch
) -> None:
    region = regions_of(pages["pdf"], 3)[0]
    table = _Block(3, "Table", (region.left, region.top, region.right, region.bottom), "| a | b |")
    install_fake_marker(monkeypatch, {3: [table]})
    ollama.replies = [(200, {"message": {"content": "Kind: table\nReference: TR-1"}})]
    engine = build_engine("marker", figures=f"ollama:{MODEL}", ollama_url=ollama.url, figure_dpi=60)

    outputs = engine.convert_pages(pages["pdf"], [3])

    assert outputs[3].markdown == "| a | b |"
    assert outputs[3].figures["none"] == 1 and outputs[3].figures["marker_blocks_replaced"] == 0


def test_figures_and_tables_need_the_marker_engine_and_an_ollama_model() -> None:
    with pytest.raises(EngineUnavailable, match="marker engine only"):
        build_engine("pymupdf", figures="ollama:qwen2.5vl:7b")
    with pytest.raises(EngineUnavailable, match="needs ollama:<model>"):
        build_engine("marker", figures="qwen2.5vl:7b")
    engine = build_engine("marker", figures="ollama:a:1", tables="ollama:b:2")
    assert engine.engine_id == "marker-fast+fig-a-1+tab-b-2"
    assert engine.settings["tables.model"] == "b:2"


# ---- the cache and the command line ------------------------------------------------

FAILED = {"regions": 2, "described": 1, "none": 0, "table": 0, "failed": 1, "errors": ["HTTP 500"]}
FINE = {"regions": 1, "described": 1, "none": 0, "table": 0, "failed": 0}


def test_what_the_model_was_asked_is_kept_with_the_page(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    engine = FakeEngine("marker-fast+fig-m", figures={1: FINE, 2: FAILED})
    options = ConvertOptions(cache_root=tmp_path / "cache")

    result = convert_pdf(pdf, engine, None, options)

    manifest = result.manifest
    assert manifest.pages[2].status == STATUS_OK  # the text is there
    assert manifest.pages[2].figures == FAILED and manifest.pages[3].figures is None
    assert manifest.pages_with_failed_requests() == [2]
    assert manifest.request_totals("figures") == {
        "regions": 3, "described": 2, "none": 0, "table": 0, "failed": 1,
    }  # fmt: skip
    assert manifest.pending_pages() == []
    assert manifest.pending_pages(retry_failed=True) == [2]
    summary = result.summary()
    assert summary["figures"]["failed"] == 1
    assert summary["failed_requests"] == [
        {"page": 2, "what": "figures", "failed": 1, "errors": ["HTTP 500"]}
    ]
    reloaded = Manifest.from_json(json.loads(json.dumps(manifest.to_json())))
    assert reloaded.pages[2].figures == FAILED
    assert PageRecord.from_json({"status": "ok"}).failed_requests == 0


def test_retry_failed_asks_again_about_a_page_whose_figure_failed(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    options = ConvertOptions(cache_root=tmp_path / "cache")
    convert_pdf(pdf, FakeEngine("marker-fast+fig-m", figures={2: FAILED}), None, options)
    second = FakeEngine("marker-fast+fig-m", figures={2: FINE})

    again = ConvertOptions(cache_root=tmp_path / "cache", retry_failed=True)
    result = convert_pdf(pdf, second, None, again)

    assert second.pages_seen == [2]
    assert result.manifest.pages_with_failed_requests() == []


def test_a_failed_figure_request_gives_exit_code_2_and_is_named(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 2)
    built: list[dict] = []

    def fake_build(spec: str, **options: object) -> FakeEngine:
        built.append({"spec": spec, **options})
        return FakeEngine("marker-fast+fig-qwen2.5vl-7b", figures={1: FINE, 2: FAILED})

    monkeypatch.setattr(cli, "build_engine", fake_build)

    code = cli.run(
        [str(pdf), "--cache", str(tmp_path / "cache"), "--figures", "ollama:qwen2.5vl:7b"]
    )

    assert code == cli.EXIT_FAILED_PAGES
    assert built[0]["figures"] == "ollama:qwen2.5vl:7b" and built[0]["figure_dpi"] == 170
    out = capsys.readouterr().out
    assert "figures: 3 drawn regions, 2 described" in out and "1 failed" in out
    assert "FAILED figures request on page 2 (1): HTTP 500" in out
    assert "--retry-failed asks again" in out


def test_the_escalation_engine_is_not_given_the_figure_model(tmp_path: Path, monkeypatch) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT])
    built: list[dict] = []

    def fake_build(spec: str, **options: object) -> FakeEngine:
        built.append({"spec": spec, **options})
        return FakeEngine(spec.split(":")[0])

    monkeypatch.setattr(cli, "build_engine", fake_build)

    cli.run(
        [str(pdf), "--cache", str(tmp_path / "c"), "--figures", "ollama:a", "--vlm", "ollama:b"]
    )

    assert [call["figures"] for call in built] == ["ollama:a", None]


# ---- scores for what a description states ------------------------------------------


def test_arrows_a_description_states_are_checked_against_the_figure() -> None:
    figure = {
        "facts": [
            {"type": "edge", "from": "Paid?", "to": "Close", "condition": "Yes", "directed": True},
            {"type": "edge", "from": "Paid?", "to": "Remind", "condition": "No", "directed": True},
            {"type": "edge", "from": "Remind", "to": "Paid?", "condition": None, "directed": True},
            {
                "type": "edge",
                "from": "Head (HQ)",
                "to": "Lead",
                "condition": None,
                "directed": False,
            },
        ]
    }
    description = (
        "Kind: flowchart\n"
        "Paid? (Yes) -> Close\n"
        "Remind -> Paid? (No) -> Remind\n"  # a chain: two arrows, both right
        "Paid? (No) -> Close\n"  # the wrong branch
        "Close -> Paid?\n"  # no such arrow
        "- Lead -> Head (HQ)\n"  # a reporting line, written upwards; the bracket is the box's
        "Description: Remind -> Close"  # made up
    )

    stated, wrong = score.edges_not_in_figure(description, [figure])

    assert stated == 7
    assert wrong == ["paid -> close (no)", "close -> paid", "remind -> close"]
    assert score.edges_not_in_figure("Mobile: 4,210", [figure]) == (0, [])
    assert score.edges_not_in_figure(description, [{"facts": []}]) == (0, [])


def test_numbers_the_page_does_not_show_are_counted_on_a_generated_page(pages) -> None:
    content = pages["contents"][2]
    figure = content.figures[0]
    page = {
        "page": 2,
        "page_class": "chart",
        "layout": content.layout,
        "text": "\n".join(content.blocks),
        "cells": None,
        "fact": None,
        "facts": content.facts,
        "figures": content.figures,
    }
    values = "\n".join(f"{fact['label']}: {fact['value']}" for fact in figure["facts"])
    description = label_description("qwen2.5vl:7b", f"Kind: bar chart\n{values}")
    good = f"{page['text']}\n\n{description}"
    # What Marker alone makes of the chart: the first value loses its last digit.
    cut = f"{page['text']}\n\n| {figure['facts'][0]['value'][:-1]} |"

    fine = score.score_page(page, good, [], count_numbers=True)
    garbled = score.score_page(page, cut, [], count_numbers=True)

    assert fine["numbers_not_on_page"] == []  # the model's name in the label is not a number
    assert fine["figures"][0]["facts_found"] == len(figure["facts"])
    assert len(garbled["numbers_not_on_page"]) == 1
    assert garbled["figures"][0]["facts_found"] == 0
    assert "numbers_written" not in score.score_page(page, good, [])
