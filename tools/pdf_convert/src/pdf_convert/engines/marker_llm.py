"""Marker's "LLM service" interface, backed by a model on a local Ollama server.

Marker can show a model the picture of a table together with its own reading of
it and take the model's corrected table (``--tables ollama:<model>``). Marker
ships an Ollama service for that, but it waits 30 seconds per request and turns
every failure into "no correction" without a trace. This one waits as long as
the converter is told to and writes every request into a ``RequestLog``: which
page, how long, whether the model changed the table, and what went wrong. The
engine reads the log after each batch, puts the counts into the manifest and
stops the run when the server was unreachable.

Two things this service decides itself, both from what the check did on the
table pages of a 194-page test set (two NIST publications and a generated file):

Which tables are shown to the model. Mode ``fast`` writes every printed line of
a table as a row of its own, so a cell that wraps over five lines becomes five
rows, four of them with an empty first cell. That is what the check repairs. The
generated tables, whose rows are one line each, came back with the same words
and the same score after about a minute per page, so with ``when="split"`` (the
default) only a table that shows the pattern is sent.

Whether a corrected table is taken. The model sometimes drops a line while it
rewrites a table: a row label, a heading inside the table. A correction that
has lost more than ``LOST_WORDS_MAX`` of the words of Marker's own table is
refused and Marker's table stays: rows may be rearranged, text may not go
missing. The refusal and the lost words are in the log.

A table of contents is never shown. Marker lays one out as a table and hands it
to the same step; its nested entries have an empty first cell and so look like
continued rows. On four of the six contents pages of the test set the page
came back without some of its page numbers and entry labels, although the
model's answer had passed the check above.
"""

from __future__ import annotations

import base64
import html
import io
import json
import re
import threading
import time
from collections import Counter
from typing import Annotated, Any

from marker.services import BaseService

from pdf_convert.engines.base import EngineError, EngineUnavailable
from pdf_convert.ollama import DEFAULT_ENDPOINT, OllamaClient

SERVICE_PATH = "pdf_convert.engines.marker_llm.RecordingOllamaService"
WHEN = ("split", "always")
# A table is split when at least this many of its body rows continue the row
# above (first cell empty, text further right), and they are at least this share
# of the body rows. A second header row, or one empty cell, is not the pattern.
SPLIT_ROWS_MIN = 2
SPLIT_ROWS_SHARE = 0.25
# A corrected table may lack this many of the words of Marker's own reading: a
# vision model spells a word of a scanned table differently now and then.
LOST_WORDS_MAX = 3
NO_CORRECTION = {"corrected_html": "No corrections needed."}

_ROW = re.compile(r"<tr\b.*?</tr>", re.I | re.S)
_CELL = re.compile(r"<(t[dh])\b[^>]*>(.*?)</t[dh]>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[a-z0-9]{2,}")
_FENCED_HTML = re.compile(r"```html\s*\n(.*?)\n```", re.S)


def table_in_prompt(prompt: str) -> str | None:
    """Marker's own reading of the table, which its prompt ends with."""
    found = _FENCED_HTML.findall(prompt)
    return found[-1] if found and "<t" in found[-1] else None


def _cell_text(inner: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", inner)).split())


def table_rows(table_html: str) -> list[tuple[bool, list[str]]]:
    """Rows of an HTML table as ``(is a header row, cell texts)``."""
    rows = []
    for row in _ROW.findall(table_html):
        cells = _CELL.findall(row)
        if cells:
            header = all(tag.lower() == "th" for tag, _ in cells)
            rows.append((header, [_cell_text(inner) for _, inner in cells]))
    return rows


def split_rows(table_html: str) -> tuple[int, int]:
    """``(rows that continue the row above, body rows)`` of an HTML table."""
    body = [cells for header, cells in table_rows(table_html) if not header]
    continued = sum(1 for cells in body if not cells[0] and any(cells[1:]))
    return continued, len(body)


def is_split(table_html: str) -> bool:
    """The table's rows are written line by line: see the module's first note."""
    continued, body = split_rows(table_html)
    return continued >= SPLIT_ROWS_MIN and continued >= SPLIT_ROWS_SHARE * body


def is_contents(block: Any) -> bool:
    """Marker calls the block a table of contents, which its table check takes in too."""
    kind = getattr(block, "block_type", None)
    return str(getattr(kind, "name", kind) or "").endswith("TableOfContents")


def lost_words(original_html: str, corrected_html: str) -> list[str]:
    """Words of ``original_html`` that ``corrected_html`` has fewer times, or not at all."""

    def words(table_html: str) -> Counter[str]:
        return Counter(_WORD.findall(_cell_text(table_html).lower()))

    missing = words(original_html) - words(corrected_html)
    return sorted(missing.elements())


class RequestLog:
    """Every request one conversion batch made through the service."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.unreachable: str | None = None
        self._lock = threading.Lock()

    def add(self, call: dict[str, Any]) -> None:
        with self._lock:
            self.calls.append(call)

    def by_page(self) -> dict[int, dict[str, Any]]:
        """Per 1-based page, what happened to its tables.

        ``checked`` were shown to the model; of those, ``corrected`` were replaced
        by the model's table, ``refused`` had a correction that lost words (they
        are listed), ``failed`` got no usable answer. Not shown: ``whole``, whose
        rows are not split, and ``contents``, the tables of contents.
        """
        pages: dict[int, dict[str, Any]] = {}
        for call in self.calls:
            if call.get("page") is None:
                continue
            tally = pages.setdefault(
                call["page"],
                {
                    "checked": 0,
                    "corrected": 0,
                    "refused": 0,
                    "failed": 0,
                    "whole": 0,
                    "contents": 0,
                    "seconds": 0.0,
                },
            )
            if call.get("skipped"):
                tally[call["skipped"]] += 1
                continue
            tally["checked"] += 1
            tally["seconds"] = round(tally["seconds"] + call["seconds"], 2)
            if call.get("error"):
                tally["failed"] += 1
                tally.setdefault("errors", []).append(str(call["error"])[:300])
            elif call.get("lost"):
                tally["refused"] += 1
                tally.setdefault("lost_words", []).append(call["lost"][:40])
            elif call.get("changed"):
                tally["corrected"] += 1
        return pages


def service_config(
    model: str, endpoint: str, timeout: float, log: RequestLog, when: str = "split"
) -> dict[str, Any]:
    """Marker configuration that switches the table check on, with this service."""
    return {
        # Only this step asks the model; Marker's other LLM steps stay off.
        "LLMTableProcessor_use_llm": True,
        # One answer per table. Marker would otherwise ask again about the model's
        # own correction when the model rates it low, and the second answer could
        # no longer be compared with what Marker read.
        "LLMTableProcessor_max_table_iterations": 1,
        "max_concurrency": 1,
        "ollama_model": model,
        "ollama_base_url": endpoint,
        "ollama_timeout": timeout,
        "tables_when": when,
        "request_log": log,
    }


class RecordingOllamaService(BaseService):
    ollama_base_url: Annotated[str, "The base url of the Ollama server."] = DEFAULT_ENDPOINT
    ollama_model: Annotated[str, "The Ollama model that is shown the table."] = ""
    ollama_timeout: Annotated[float, "Seconds to wait for one answer."] = 300.0
    ollama_num_ctx: Annotated[int, "Context size the model is loaded with."] = 8192
    ollama_num_predict: Annotated[int, "The most tokens one answer may have."] = 4096
    tables_when: Annotated[str, "Which tables are shown to the model: split or always."] = "split"
    # Not an option of the service: the engine's log for this batch.
    request_log: Any = None

    def process_images(self, images: list) -> list[str]:
        encoded = []
        for image in images:
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="PNG")
            encoded.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
        return encoded

    def __call__(
        self,
        prompt: str,
        image: Any,
        block: Any,
        response_schema: Any,
        max_retries: int | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        """Ask the model; return its answer as a dict, or ``{}`` when the request failed.

        Marker treats ``{}`` as "leave the table as it is". The failure is in the log.
        A table that is not shown to the model, or whose correction is refused, gets
        the answer "No corrections needed", which Marker also leaves alone.
        """
        started = time.perf_counter()
        page = getattr(block, "page_id", None)
        call: dict[str, Any] = {
            "page": page + 1 if page is not None else None,
            "block": str(block.id) if block is not None else None,
        }
        original = table_in_prompt(prompt)
        skipped = None
        if is_contents(block):
            skipped = "contents"
        elif self.tables_when == "split" and original is not None and not is_split(original):
            skipped = "whole"
        if skipped:
            call.update(skipped=skipped, seconds=0.0)
            if self.request_log is not None:
                self.request_log.add(call)
            return dict(NO_CORRECTION)
        schema = response_schema.model_json_schema()
        payload = {
            "model": self.ollama_model,
            "stream": False,
            "keep_alive": "30m",
            "format": schema,
            "messages": [
                {"role": "user", "content": prompt, "images": self.format_image_for_llm(image)}
            ],
            "options": {
                "temperature": 0,
                "num_ctx": self.ollama_num_ctx,
                "num_predict": self.ollama_num_predict,
            },
        }
        answer: dict[str, Any] = {}
        try:
            data = OllamaClient(self.ollama_base_url).request(
                "/api/chat", payload, timeout=float(self.ollama_timeout)
            )
            content = str((data.get("message") or {}).get("content") or "")
            if data.get("done_reason") == "length":
                raise EngineError(
                    f"answer hit the {self.ollama_num_predict}-token limit before it was complete"
                )
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise EngineError("the model did not answer with a JSON object")
            answer = parsed
            corrected = str(answer.get("corrected_html", ""))
            call["changed"] = bool(corrected) and "no corrections needed" not in corrected.lower()
            if call["changed"] and original is not None:
                lost = lost_words(original, corrected)
                if len(lost) > LOST_WORDS_MAX:
                    call.update(changed=False, lost=lost)
                    answer = dict(NO_CORRECTION)
        except EngineUnavailable as exc:
            call["error"] = str(exc)
            if self.request_log is not None:
                self.request_log.unreachable = str(exc)
        except (EngineError, ValueError) as exc:  # ValueError covers a reply that is not JSON
            call["error"] = f"{type(exc).__name__}: {exc}"
        call["seconds"] = round(time.perf_counter() - started, 2)
        if self.request_log is not None:
            self.request_log.add(call)
        return answer
