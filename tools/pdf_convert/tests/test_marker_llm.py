"""Marker's table check through a local model: every request and every failure is on record."""

from __future__ import annotations

import json
import types

from PIL import Image
from pydantic import BaseModel

from fakes import FakeOllama
from pdf_convert.engines.marker_llm import (
    SERVICE_PATH,
    RecordingOllamaService,
    RequestLog,
    is_contents,
    is_split,
    lost_words,
    service_config,
    split_rows,
    table_in_prompt,
)

MODEL = "qwen2.5vl:3b"


class TableSchema(BaseModel):
    comparison: str
    corrected_html: str
    analysis: str
    score: int


def answer(html: str) -> tuple[int, dict]:
    reply = {"comparison": "c", "corrected_html": html, "analysis": "a", "score": 5}
    return 200, {"message": {"content": json.dumps(reply)}}


def ask(ollama: FakeOllama, log: RequestLog, page_id: int = 4) -> dict:
    service = RecordingOllamaService(service_config(MODEL, ollama.url, 30.0, log))
    block = types.SimpleNamespace(page_id=page_id, id=f"/page/{page_id}/Table/3")
    return service("Check this table.", Image.new("RGB", (40, 20), "white"), block, TableSchema)


def test_the_service_is_the_one_the_engine_names() -> None:
    module, _, name = SERVICE_PATH.rpartition(".")
    assert (module, name) == (RecordingOllamaService.__module__, RecordingOllamaService.__name__)


def test_only_the_table_step_is_switched_on() -> None:
    config = service_config(MODEL, "http://host:1", 120.0, RequestLog())
    assert config["LLMTableProcessor_use_llm"] is True
    assert "use_llm" not in config  # Marker's other LLM steps stay off
    assert config["ollama_model"] == MODEL and config["ollama_timeout"] == 120.0


def test_answers_are_returned_and_counted_by_page(ollama: FakeOllama) -> None:
    ollama.replies = [
        answer("<table><tr><td>1</td></tr></table>"),
        answer("No corrections needed."),
    ]
    log = RequestLog()

    first = ask(ollama, log)
    second = ask(ollama, log)

    assert first["corrected_html"].startswith("<table>") and first["score"] == 5
    assert second["corrected_html"] == "No corrections needed."
    request = ollama.requests[0]
    assert request["model"] == MODEL and len(request["messages"][0]["images"]) == 1
    assert request["format"]["properties"].keys() >= {"corrected_html", "score"}
    tally = log.by_page()[5]  # pages are counted from 1
    assert (tally["checked"], tally["corrected"], tally["failed"]) == (2, 1, 0)
    assert log.unreachable is None


def test_a_failed_request_leaves_the_table_alone_and_is_on_record(ollama: FakeOllama) -> None:
    ollama.replies = [
        (500, {"error": "model runner has unexpectedly stopped"}),
        (200, {"message": {"content": "not json at all"}}),
        (200, {"message": {"content": "{}"}, "done_reason": "length"}),
    ]
    log = RequestLog()

    answers = [ask(ollama, log) for _ in range(3)]

    assert answers == [{}, {}, {}]  # Marker reads {} as "keep the table as it is"
    tally = log.by_page()[5]
    assert (tally["checked"], tally["corrected"], tally["failed"]) == (3, 0, 3)
    assert "HTTP 500" in tally["errors"][0]
    assert "token limit" in tally["errors"][2]


# ---- which tables are shown, and which corrections are taken ---------------------------


def table(rows: list[tuple[str, ...]], header: tuple[str, ...] = ("Source", "Description")) -> str:
    head = "<tr>" + "".join(f"<th>{cell}</th>" for cell in header) + "</tr>"
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><tbody>{head}{body}</tbody></table>"


# As Marker fast writes a table whose cells wrap: one row per printed line.
SPLIT = table(
    [
        ("SIEMs", "Security Information and Event Management products are similar to IDPS"),
        ("", "products, but they generate alerts based on analysis of log data."),
        ("File integrity", "File integrity checking software can detect changes made to"),
        ("checking", "important files during incidents. It uses a hashing algorithm to"),
        ("software", "obtain a cryptographic checksum for each designated file."),
        ("", "If the file is altered, the checksums will not match."),
    ]
)
WHOLE = table([("Bokafu", "1,200.50"), ("Mesola", "388.00"), ("", "Total 1,588.50")])
REPAIRED = table(
    [
        (
            "SIEMs",
            "Security Information and Event Management products are similar to IDPS products, "
            "but they generate alerts based on analysis of log data.",
        ),
        (
            "File integrity checking software",
            "File integrity checking software can detect changes made to important files during "
            "incidents. It uses a hashing algorithm to obtain a cryptographic checksum for each "
            "designated file. If the file is altered, the checksums will not match.",
        ),
    ]
)
# The model put the rows together and dropped the first one on the way.
ROW_LOST = table([("File integrity checking software", "It uses a hashing algorithm.")])


def markers_prompt(table_html: str) -> str:
    """The end of Marker's own prompt: an example table, then the table to check."""
    return (
        "You are a text correction expert.\n**Example:**\nInput:\n```html\n<table><tr><th>First "
        "Name</th></tr></table>\n```\nOutput:\n```html\nNo corrections needed.\n```\n"
        f"**Input:**\n```html\n{table_html}\n```\n"
    )


def check(ollama: FakeOllama, log: RequestLog, table_html: str, when: str = "split") -> dict:
    service = RecordingOllamaService(service_config(MODEL, ollama.url, 30.0, log, when))
    block = types.SimpleNamespace(page_id=36, id="/page/36/Table/2")
    image = Image.new("RGB", (40, 20), "white")
    return service(markers_prompt(table_html), image, block, TableSchema)


def test_a_table_written_line_by_line_is_told_from_one_with_whole_rows() -> None:
    assert table_in_prompt(markers_prompt(SPLIT)) == SPLIT  # not the example further up
    assert table_in_prompt("Check this table.") is None
    assert split_rows(SPLIT) == (2, 6)
    assert is_split(SPLIT)
    assert split_rows(WHOLE) == (1, 3)  # one row without a label is not the pattern
    assert not is_split(WHOLE)
    # A second header row with an empty first cell is a header, not a continued row.
    merged = "<table><tr><th>Site</th><th>2024</th></tr><tr><th></th><th>Opening</th></tr>"
    assert split_rows(merged + "<tr><td>Bokafu</td><td>1</td></tr></table>") == (0, 1)
    assert lost_words(SPLIT, REPAIRED) == []
    lost = lost_words(SPLIT, ROW_LOST)
    assert {"siems", "alerts", "checksums"} <= set(lost)
    assert "hashing" not in lost and lost == sorted(lost)


def test_one_answer_per_table_and_the_mode_reach_marker() -> None:
    config = service_config(MODEL, "http://host:1", 120.0, RequestLog())
    assert config["LLMTableProcessor_max_table_iterations"] == 1
    assert config["tables_when"] == "split"
    assert service_config(MODEL, "http://host:1", 1.0, RequestLog(), "always")["tables_when"] == (
        "always"
    )


def test_a_table_with_whole_rows_is_not_shown_to_the_model(ollama: FakeOllama) -> None:
    log = RequestLog()

    kept = check(ollama, log, WHOLE)

    assert kept == {"corrected_html": "No corrections needed."}  # Marker leaves the table alone
    assert ollama.requests == []
    tally = log.by_page()[37]
    assert (tally["whole"], tally["checked"], tally["failed"], tally["seconds"]) == (1, 0, 0, 0.0)

    ollama.replies = [answer("No corrections needed.")]
    check(ollama, log, WHOLE, when="always")
    assert len(ollama.requests) == 1
    assert log.by_page()[37]["checked"] == 1


def test_a_table_of_contents_is_never_shown_to_the_model(ollama: FakeOllama) -> None:
    """Its nested entries have an empty first cell and look like continued rows."""
    contents = table(
        [
            ("1.", "Introduction", "1"),
            ("", "1.1 Authority", "1"),
            ("", "1.2 Purpose and Scope", "1"),
            ("2.", "Organizing a Capability", "6"),
        ],
        header=("", "Section", "Page"),
    )
    assert is_split(contents)
    assert is_contents(types.SimpleNamespace(block_type="TableOfContents"))
    assert is_contents(
        types.SimpleNamespace(block_type=types.SimpleNamespace(name="TableOfContents"))
    )
    assert not is_contents(types.SimpleNamespace(block_type="Table"))
    assert not is_contents(types.SimpleNamespace(page_id=1))

    for when in ("split", "always"):
        log = RequestLog()
        service = RecordingOllamaService(service_config(MODEL, ollama.url, 30.0, log, when))
        block = types.SimpleNamespace(
            page_id=8, id="/page/8/TableOfContents/1", block_type="TableOfContents"
        )
        kept = service(markers_prompt(contents), Image.new("RGB", (40, 20)), block, TableSchema)

        assert kept == {"corrected_html": "No corrections needed."}
        assert (log.by_page()[9]["contents"], log.by_page()[9]["checked"]) == (1, 0)
    assert ollama.requests == []


def test_a_correction_is_taken_when_it_keeps_the_words_and_refused_when_it_loses_them(
    ollama: FakeOllama,
) -> None:
    ollama.replies = [answer(REPAIRED), answer(ROW_LOST)]
    log = RequestLog()

    taken = check(ollama, log, SPLIT)
    refused = check(ollama, log, SPLIT)

    assert taken["corrected_html"] == REPAIRED
    assert refused == {"corrected_html": "No corrections needed."}  # Marker's own table stays
    tally = log.by_page()[37]
    assert (tally["checked"], tally["corrected"], tally["refused"], tally["failed"]) == (2, 1, 1, 0)
    assert "alerts" in tally["lost_words"][0]  # what would have gone missing is on record


def test_an_unreachable_server_is_flagged_for_the_engine() -> None:
    log = RequestLog()
    service = RecordingOllamaService(service_config(MODEL, "http://127.0.0.1:9", 5.0, log))
    block = types.SimpleNamespace(page_id=0, id="/page/0/Table/1")

    assert service("Check.", Image.new("RGB", (8, 8)), block, TableSchema) == {}
    assert "cannot reach Ollama" in log.unreachable
    assert log.by_page()[1]["failed"] == 1
