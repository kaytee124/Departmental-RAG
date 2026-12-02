"""Engine helpers and the Ollama client, against a local fake server."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from fakes import SCAN, FakeOllama, make_pdf
from pdf_convert.engines import EngineUnavailable, build_engine, parse_engine_spec
from pdf_convert.engines.marker_engine import plain_numbers, split_paginated_markdown
from pdf_convert.engines.ollama_engine import NO_TEXT_SENTINEL, OllamaEngine, strip_code_fence


def test_parse_engine_spec() -> None:
    assert parse_engine_spec("marker") == ("marker", None)
    assert parse_engine_spec("ollama:qwen2.5vl:3b") == ("ollama", "qwen2.5vl:3b")
    assert parse_engine_spec(" PyMuPDF ") == ("pymupdf", None)


def test_build_engine_ids() -> None:
    assert build_engine("ollama:qwen2.5vl:3b").engine_id == "ollama-qwen2.5vl-3b"
    assert build_engine("pymupdf").engine_id == "pymupdf"
    assert build_engine("marker", mode="balanced").engine_id == "marker-balanced"
    with pytest.raises(EngineUnavailable, match="unknown engine"):
        build_engine("tesseract")
    with pytest.raises(EngineUnavailable, match="needs a model"):
        build_engine("ollama")
    with pytest.raises(EngineUnavailable, match="marker mode"):
        build_engine("marker", mode="turbo")


def test_marker_keeps_text_that_only_looks_like_a_footer() -> None:
    """Marker's positional header/footer rule drops short closing paragraphs: off by default."""
    engine = build_engine("marker")
    config = engine.marker_config([3, 4])
    assert config["page_range"] == [2, 3]
    assert (config["header_zone"], config["footer_zone"]) == (0.0, 0.0)
    assert engine.settings == {"positional_margins": False, "plain_numbers": True}

    upstream = build_engine("marker", positional_margins=True)
    assert "header_zone" not in upstream.marker_config([1])
    assert "footer_zone" not in upstream.marker_config([1])
    assert upstream.settings == {"positional_margins": True, "plain_numbers": True}


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        # As Marker wrote them in the 10,000-page benchmark file.
        (
            "The Lanade outlet closed its 2017 audit with  $3 7$  open findings.",
            "The Lanade outlet closed its 2017 audit with 37 open findings.",
        ),
        (
            "The Pabuya depot closed its  $2 0 2 5$  audit with  $2 9$  open findings.",
            "The Pabuya depot closed its 2025 audit with 29 open findings.",
        ),
        (
            "| TR-499251 | Lolesaro | \\$7 , 4 1 7\\$ | 284                | 229,537.27  |",
            "| TR-499251 | Lolesaro | 7,417 | 284                | 229,537.27  |",
        ),
        (
            "| Yewapu | 36,183     | \\$7\\$              |",
            "| Yewapu | 36,183     | 7              |",
        ),
        # The other places Marker's renderer puts inline math.
        ("must be tested every  $1 7 9$ .", "must be tested every 179."),
        ("the total ( $3 7$ ) was agreed", "the total (37) was agreed"),
        (
            "rose by  $3 7$ % in a year, from  $1 , 2 0 0$ ,  $4 1$  sites",
            "rose by 37% in a year, from 1,200, 41 sites",
        ),
        ("$2 0 2 5$  audit plan", "2025 audit plan"),
        ("audit plan  $0 . 5$", "audit plan 0.5"),
        ("## Total $3 7$ items", "## Total 37 items"),  # a heading keeps one space only
        ("| about $3 7$ items | $7 , 4 1 7$   |", "| about 37 items | 7,417  |"),
    ],
)
def test_marker_number_spelled_as_a_formula_is_written_as_the_number(written, expected) -> None:
    assert plain_numbers(written) == expected


@pytest.mark.parametrize(
    "written",
    [
        "where  $x = 5$  and  $1, 2, 3$  hold",  # a formula, and a list that is not one number
        "half of  $12 , 34$  is not a number written the English way",
        "so\n\n$$3 7$$",  # display math
        "```\necho $1 2$ and $37$\n```",  # code
        "costs \\$5 and \\$7 per unit, or \\$100\\$ as printed",  # the document's own dollar signs
        "| Price             | \\$5 \\$7       |",
        "| 654,795.99    | \\$\\mid\\$ | Pending  |",
        "as soon as the report is issued  $-$  because the regulator may ask",
    ],
)
def test_marker_formulas_and_dollar_signs_are_left_alone(written) -> None:
    assert plain_numbers(written) == written


class _FakePdfConverter:
    """Stands in for ``marker.converters.pdf.PdfConverter``: returns what Marker would."""

    def __init__(self, artifact_dict: dict, config: dict) -> None:
        self.config = config

    def __call__(self, path: str) -> types.SimpleNamespace:
        dashes = "-" * 48
        pages = {
            0: "Tested every  $1 7 9$  days.",
            1: "| Site | Open items |\n|------|------------|\n| Lolesaro | \\$7 , 4 1 7\\$ |",
        }
        return types.SimpleNamespace(
            markdown="".join(
                f"\n\n{{{index}}}{dashes}\n\n{pages[index]}" for index in self.config["page_range"]
            ),
            metadata={
                "page_stats": [
                    {"page_id": 0, "text_extraction_method": "pdftext"},
                    {"page_id": 1, "text_extraction_method": "surya"},
                ]
            },
        )


def test_marker_pages_come_back_with_plain_numbers(monkeypatch, tmp_path: Path) -> None:
    _fake_marker(monkeypatch, None)
    converters = types.ModuleType("marker.converters")
    converters.__path__ = []
    pdf_module = types.ModuleType("marker.converters.pdf")
    pdf_module.PdfConverter = _FakePdfConverter
    monkeypatch.setitem(sys.modules, "marker.converters", converters)
    monkeypatch.setitem(sys.modules, "marker.converters.pdf", pdf_module)

    outputs = build_engine("marker").convert_pages(tmp_path / "any.pdf", [1, 2])

    assert outputs[1].markdown == "Tested every 179 days."
    assert outputs[1].note is None  # read from the text layer
    assert outputs[2].markdown.endswith("| Lolesaro | 7,417 |")
    assert outputs[2].note == "ocr:surya"


class _FakeVlmServer:
    """Stands in for Marker's inference manager."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.starts = 0

    def start(self) -> None:
        self.starts += 1
        if self.error is not None:
            raise self.error


def _fake_marker(monkeypatch: pytest.MonkeyPatch, server: _FakeVlmServer | None) -> None:
    """Replace ``marker.models`` so that no model is loaded and no server is started."""
    package = types.ModuleType("marker")
    package.__path__ = []
    models = types.ModuleType("marker.models")
    models.create_model_dict = lambda **_: {"inference_manager": server} if server else {}
    models.shutdown_models = lambda _models: None
    monkeypatch.setitem(sys.modules, "marker", package)
    monkeypatch.setitem(sys.modules, "marker.models", models)


def test_marker_balanced_starts_its_vlm_server_before_the_first_page(monkeypatch) -> None:
    server = _FakeVlmServer()
    _fake_marker(monkeypatch, server)

    build_engine("marker", mode="balanced").preflight()

    assert server.starts == 1


def test_marker_balanced_stops_when_its_vlm_server_cannot_start(monkeypatch) -> None:
    """Marker itself would wait, then quietly read the pages with the CPU OCR."""
    log = "\n".join(f"server log line {number}" for number in range(1, 101))
    error = RuntimeError(f"vllm server failed to become healthy within 600.0s.\n{log}")
    server = _FakeVlmServer(error)
    _fake_marker(monkeypatch, server)
    engine = build_engine("marker", mode="balanced")

    with pytest.raises(EngineUnavailable) as raised:
        engine.preflight()

    message = str(raised.value)
    assert "mode 'balanced' could not be started (RuntimeError)" in message
    assert "failed to become healthy within 600.0s" in message  # what happened
    assert "server log line 100" in message  # and the end of the server's log
    assert "server log line 50" not in message
    assert engine._models is None  # nothing half-loaded is left behind for a retry


def test_marker_balanced_needs_marker_to_expose_the_server(monkeypatch) -> None:
    _fake_marker(monkeypatch, None)
    with pytest.raises(EngineUnavailable, match="does not expose its VLM server"):
        build_engine("marker", mode="balanced").preflight()


def test_marker_fast_never_touches_the_vlm_server(monkeypatch) -> None:
    server = _FakeVlmServer(RuntimeError("no GPU here"))
    _fake_marker(monkeypatch, server)

    build_engine("marker", mode="fast").preflight()

    assert server.starts == 0


def test_split_paginated_markdown() -> None:
    dashes = "-" * 48
    markdown = (
        f"{{3}}{dashes}\n\n## Heading\n\nFirst page.\n\n"
        f"{{4}}{dashes}\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        f"{{5}}{dashes}\n\n"
    )
    assert split_paginated_markdown(markdown) == {
        4: "## Heading\n\nFirst page.",
        5: "| a | b |\n|---|---|\n| 1 | 2 |",
        6: "",
    }
    assert split_paginated_markdown("no markers here") == {}


def test_strip_code_fence() -> None:
    assert strip_code_fence("```markdown\n# Title\n\nBody\n```") == "# Title\n\nBody"
    assert strip_code_fence("```\nplain\n```") == "plain"
    assert strip_code_fence("Text with ```inline``` fences ```kept```") == (
        "Text with ```inline``` fences ```kept```"
    )


# ---- Ollama -----------------------------------------------------------------------


def test_ollama_preflight_reports_missing_model(ollama: FakeOllama) -> None:
    engine = OllamaEngine("qwen2.5-vl:3b", ollama.url)  # the tag v1 used; it does not exist
    with pytest.raises(EngineUnavailable) as error:
        engine.preflight()
    assert "'qwen2.5-vl:3b' is not pulled" in str(error.value)
    assert "qwen2.5vl:3b" in str(error.value)  # tells the user what is there


def test_ollama_preflight_ok_and_versions(ollama: FakeOllama) -> None:
    engine = OllamaEngine("qwen2.5vl:3b", ollama.url)
    engine.preflight()
    assert engine.versions() == {
        "model": "qwen2.5vl:3b",
        "render_dpi": "150",
        "ollama": "0.0.test",
        "model_digest": "abcdef012345",
    }


def test_ollama_unreachable_server_is_unavailable(tmp_path: Path) -> None:
    engine = OllamaEngine("qwen2.5vl:3b", "http://127.0.0.1:9")  # nothing listens here
    with pytest.raises(EngineUnavailable, match="cannot reach Ollama"):
        engine.preflight()


def test_ollama_transcribes_pages_two_at_a_time(tmp_path: Path, ollama: FakeOllama) -> None:
    pdf = make_pdf(tmp_path / "scan.pdf", [SCAN] * 5)
    ollama.delay = 0.15
    engine = OllamaEngine("qwen2.5vl:3b", ollama.url, dpi=50)
    try:
        outputs = engine.convert_pages(pdf, [1, 2, 3, 4, 5])
    finally:
        engine.close()

    assert sorted(outputs) == [1, 2, 3, 4, 5]
    assert all(out.markdown == "# Transcribed\n\nPage text." for out in outputs.values())
    assert all(out.error is None and out.seconds > 0 for out in outputs.values())
    assert ollama.max_in_flight == 2
    request = ollama.requests[0]
    assert request["model"] == "qwen2.5vl:3b"
    assert request["stream"] is False
    assert request["options"]["temperature"] == 0
    assert len(request["messages"][0]["images"]) == 1


def test_ollama_errors_are_recorded_not_swallowed(tmp_path: Path, ollama: FakeOllama) -> None:
    pdf = make_pdf(tmp_path / "scan.pdf", [SCAN] * 5)
    ollama.replies = [
        (500, {"error": "model runner has unexpectedly stopped"}),
        (200, {"message": {"content": ""}}),
        (200, {"message": {"content": "abc " * 50}, "done_reason": "length"}),
        (200, {"message": {"content": NO_TEXT_SENTINEL}}),
        (200, {"message": {"content": "```markdown\n# Real text\n```"}}),
    ]
    engine = OllamaEngine("qwen2.5vl:3b", ollama.url, dpi=50, concurrency=1)
    try:
        outputs = engine.convert_pages(pdf, [1, 2, 3, 4, 5])
    finally:
        engine.close()

    assert "HTTP 500" in outputs[1].error and "unexpectedly stopped" in outputs[1].error
    assert outputs[2].error == "model returned an empty response"
    assert "token limit" in outputs[3].error
    assert (
        outputs[4].error is None and outputs[4].markdown == "" and outputs[4].note == "vlm_no_text"
    )
    assert outputs[5].markdown == "# Real text"
